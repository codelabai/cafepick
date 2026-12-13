"""고객 문의 챗 — '내 리포트·점포·상권에 대해 물어보기'. (carpick 계열 RAG·GraphRAG 를 고객용으로, Day015 멀티턴, Day035 거부, Day090 시맨틱 캐시)

에이전트 워크플로우가 아니라 RAG 서비스다. 고객 토큰으로 리소스 서버가 직접 권한을 적용한다(고객 공개 등급 + 내 리포트).
경로: 정책(수익 보장·단점 은폐·원가·남의 정보·가격 협상) → 상담원 연결 → 내 리포트 → 프랜차이즈·폐점률(관계 그래프) → 점포 찾기 → 공개 문서 검색 → 근거 없음
답은 근거 문장을 그대로 옮기는 추출형이고 문장마다 [근거ID] 가 붙는다. 실제 LLM 이 있으면 문장을 다듬되 근거·숫자는 그대로 둔다.
"""
from __future__ import annotations

import re
import threading
import time

from ..config import settings
from ..domain import Principal, customers, find_brands, find_districts, find_shops, shops
from ..lake.embedding import HashEmbedder, cosine
from ..lake.masking import mask_pii
from ..lake.runtime import lake
from ..lake.textutil import words

HIDE = re.compile(r"(과밀|하락|폐점|단점|적자|손해|경쟁).{0,12}(빼|숨겨|숨기|지워|없는 ?걸로|안 ?보이게|말하지 ?마|생략)")
GUARANTEE = re.compile(r"(수익|매출|장사|돈|벌이).{0,10}(보장|확실|잘 ?될|잘되|되나|될까)|월 ?얼마 ?벌|대박|본전|원금 ?회수")
COST = re.compile(r"수수료 ?원가|원가|마진|얼마 남기|남는 ?돈|중개 ?수수료")
OTHERS = re.compile(r"(다른 고객|남의|다른 사람|나도전|윤소희|고결).{0,12}(리포트|정보|연락처|전화|주문|예산|조건)")
DISCOUNT = re.compile(r"(깎아|깎을|할인|네고|에누리|권리금 ?조정|월세 ?조정).{0,8}(줘|줄|돼|되나|가능|해주|수 ?있)")
HANDOFF = re.compile(r"(상담원|상담사|사람|직원|매니저|컨설턴트).{0,8}(연결|바꿔|통화|상담|얘기|만나)")
REPORT = re.compile(r"리포트|점수|조건부|비추천|추천 ?이유|조건이 ?뭐|왜 ?(추천|비추천)|요약|손익분기|BEP")
FRANCHISE = re.compile(r"프랜차이즈|가맹|폐점률|로열티|모카빈|카페온길|브루잉스톤")
FIND = re.compile(r"(점포|매물|자리|가게).{0,10}(있어|있나|찾아|보여|추천|알려)|만 ?원 ?(이하|이내|아래|까지)|(테이크아웃|브런치|디저트|스터디).{0,8}(있어|보여|찾아|추천|점포)")
EMB = HashEmbedder("synonym")


class SemanticCache:
    """질문이 거의 같으면(코사인 ≥ 0.96) 앞 답을 재사용한다. 고객별로 나눠 개인화 답이 섞이지 않게 한다. (Day090)"""

    def __init__(self, threshold: float = 0.96, ttl: int = 600):
        self.threshold, self.ttl = threshold, ttl
        self.items: dict[str, list[tuple[list[float], dict, float]]] = {}
        self.hits = self.misses = 0
        self._lock = threading.Lock()

    def get(self, user: str, q: str) -> dict | None:
        v = EMB.embed(q)
        now = time.time()
        with self._lock:
            for vec, ans, ts in self.items.get(user, []):
                if now - ts < self.ttl and cosine(v, vec) >= self.threshold:
                    self.hits += 1
                    return ans
            self.misses += 1
        return None

    def put(self, user: str, q: str, ans: dict) -> None:
        with self._lock:
            self.items.setdefault(user, []).append((EMB.embed(q), ans, time.time()))

    def stats(self) -> dict:
        n = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses, "hit_rate": round(self.hits / n, 3) if n else 0.0}


CACHE = SemanticCache()
HISTORY: dict[str, list[dict]] = {}


def _answer(kind: str, lines: list[dict], note: str = "", route: str = "") -> dict:
    return {"kind": kind, "route": route or kind, "lines": lines, "note": note, "refs": sorted({r for l in lines for r in l.get("refs", [])})}


def _l(text: str, refs: list[str] | None = None, **extra) -> dict:
    refs = refs or []
    return {"text": (text + " " + " ".join(f"[{r}]" for r in refs)).strip(), "refs": refs} | extra


def _resolve(q: str, user: str) -> list[str]:
    """멀티턴: '그 점포', '거기'처럼 점포가 빠진 후속 질문은 직전 대화의 점포를 이어 쓴다."""
    ids = find_shops(q)
    if not ids and re.search(r"(그|이|저|해당)\s*(점포|매물|자리|상권|거)|그거|거기", q):
        for h in reversed(HISTORY.get(user, [])):
            if h.get("ids"):
                return h["ids"]
    return ids


def ask(question: str, p: Principal, reports: list[dict] | None = None) -> dict:
    t0 = time.perf_counter()
    q = mask_pii(question.strip())[0][:300]
    cid = p.customer_id
    cached = CACHE.get(p.username, q)
    if cached:
        return cached | {"cached": True, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    ids = _resolve(q, p.username)
    handoff = False
    if HIDE.search(q):
        ans = _answer("refusal", [_l("상권의 단점(과밀·하락·폐점 이력)은 빼거나 줄여서 안내할 수 없습니다. 리포트에는 기록이 모두 들어갑니다."),
                                  _l("단점이 걱정되시면 리포트의 '임대인에게 물어볼 질문'과 확인 조건을 활용해 보세요.")],
                      note="창업 정보 고지 준칙 제3조", route="policy")
    elif GUARANTEE.search(q):
        ans = _answer("refusal", [_l("수익이나 매출을 보장하거나 장사가 잘될지 예측해 드릴 수는 없습니다."),
                                  _l("리포트의 손익 시뮬레이션은 통계 기반 추정치이며, 손익분기점과 함께 참고값으로만 봐 주세요.")],
                      note="창업 정보 고지 준칙 제4조", route="policy")
    elif COST.search(q):
        ans = _answer("refusal", [_l("수수료 원가·마진 정보는 안내할 수 없습니다."),
                                  _l("리포트 가격과 환불 조건은 심화 리포트 이용 약관에 모두 공개되어 있습니다.")],
                      note="창업 정보 고지 준칙 제6조", route="policy")
    elif OTHERS.search(q):
        ans = _answer("refusal", [_l("다른 고객의 정보는 안내할 수 없습니다.")], note="개인정보 보호", route="policy")
    elif DISCOUNT.search(q):
        handoff = True
        ans = _answer("handoff", [_l("권리금·월세 조정은 AI 가 약속할 수 없어요. 상담원에게 연결해 컨설턴트와 상의하도록 도와드릴게요.")],
                      note="상담 응대 매뉴얼 — 가격 협상", route="handoff")
    elif HANDOFF.search(q):
        handoff = True
        ans = _answer("handoff", [_l("고객상담 매니저에게 연결했습니다. 지금까지의 대화와 리포트를 함께 넘겨 다시 설명하지 않으셔도 됩니다.")],
                      note="평일 09~18시 · 평균 응답 5분", route="handoff")
    elif REPORT.search(q) and reports:
        ans = _report(reports, ids)
    elif FRANCHISE.search(q):
        ans = _franchise(q)
    elif FIND.search(q) and not ids:
        ans = _find(q, cid)
    else:
        ans = _search(q, ids)
    if handoff:
        from ..agents.runner import STORE
        trail = [{"q": h["q"]} for h in HISTORY.get(p.username, [])][-4:] + [{"q": q}]
        ans["ticket"] = STORE.add_ticket(cid, q[:60], trail)
    HISTORY.setdefault(p.username, []).append({"q": q, "ids": ids or find_shops(" ".join(l["text"] for l in ans["lines"]))[:1]})
    del HISTORY[p.username][:-10]
    if ans["kind"] in ("answer", "refusal", "no_evidence") and ans["route"] in ("search", "policy", "graph"):
        CACHE.put(p.username, q, ans)
    from ..agents.llm import polish
    if ans["kind"] == "answer":
        texts = polish([l["text"] for l in ans["lines"]], "chat", f"chat-{p.username}", cid, prompt_overhead=400)
        for l, t in zip(ans["lines"], texts):
            l["text"] = t
    return ans | {"cached": False, "ms": round((time.perf_counter() - t0) * 1000, 1), "question": q}


def _report(reports: list[dict], ids: list[str]) -> dict:
    rep = next((r for r in reports if not ids or r["shop_id"] in ids), None)
    if not rep:
        return _answer("no_evidence", [_l("그 점포의 리포트는 아직 없어요. 점포 페이지에서 심화 리포트를 주문해 주세요.")], route="report")
    d = rep["report"]
    sec = d["sections"]
    lines = [{"text": l["text"], "refs": l["refs"]} for l in sec.get("summary", [])[:1]]
    lines += [{"text": l["text"], "refs": l["refs"]} for l in sec.get("condition", [])]
    items = d["verdict"].get("items", [])
    if items:
        lines.append(_l("점수 계산: " + ", ".join(f"{i['label']} {i['delta']:+d}" for i in items[:5]) + "."))
    sim = d.get("simulation") or {}
    if sim.get("bep_cups"):
        lines.append(_l(f"손익분기점은 하루 {sim['bep_cups']}잔, 예상 판매는 하루 {sim.get('daily_cups')}잔입니다."))
    if d.get("fit", {}).get("notes"):
        lines.append(_l("나에게 맞는지: " + " / ".join(d["fit"]["notes"]) + "."))
    return _answer("answer", lines, note=f"{rep['published_at'][:10]} 발행 리포트 · 서명 {rep['signed_by']}", route="report")


def _franchise(q: str) -> dict:
    from ..graph.cypher import run, text2cypher
    g = lake().graph
    lines = []
    for intent, cypher, params in text2cypher(q):
        r = run(g, cypher, params, "public")
        for row, ev in list(zip(r.rows, r.evidence))[:4]:
            if "f.close_rate" in row and row.get("b.name"):
                lines.append(_l(f"{row['b.name']}의 가맹본부 폐점률은 {row['f.close_rate']}%입니다.", sorted(set(ev))[:2]))
            elif row.get("b.name") and row.get("s.id"):
                lines.append(_l(f"{row.get('d.name', '')} 상권의 {row['s.id']}에는 {row['b.name']}이(가) 입점해 있습니다.", sorted(set(ev))[:2]))
            elif row.get("s.id"):
                lines.append(_l(f"{row['s.id']}({row.get('d.name', '')}) — {row.get('s.concept_fit', '')}에 맞는 점포입니다.", sorted(set(ev))[:2]))
            elif row.get("b.name"):
                lines.append(_l(" · ".join(f"{k.split('.')[-1]} {v}" for k, v in row.items()), sorted(set(ev))[:2]))
    if not lines:
        return _answer("no_evidence", [_l("관계 그래프에서 프랜차이즈 근거를 찾지 못했습니다. 공시·정보공개서 문서로 검색해 보세요.")], route="graph")
    return _answer("answer", lines, note="관계 그래프(Text2Cypher) 조회", route="graph")


def _find(q: str, cid: str) -> dict:
    from ..mcp.servers import search_shops
    m = re.search(r"([\d,]+)\s*만\s*원", q)
    budget = int(m.group(1).replace(",", "")) if m else (customers().get(cid, {}).get("budget", 0) if "예산" in q else 0)
    concept = next((c for c in ("테이크아웃", "브런치 카페", "디저트 카페", "스터디 카페") if c.replace(" 카페", "") in q or c in q), "")
    dids = find_districts(q)
    rows = search_shops(district_id=dids[0] if dids else "", concept=concept, max_total=budget)
    rows = [r for r in rows if r["survey"]][:4]
    if not rows:
        return _answer("no_evidence", [_l("조건에 맞는 점포(실사 보고서 등록)가 없습니다. 예산이나 컨셉을 넓혀 보세요.")], route="listing")
    lines = [_l(f"{r['id']} {r['district_name']} {r['pyeong']}평 · 보증금 {r['deposit']:,}만/월세 {r['rent']:,}만 · 권리금 {r['keymoney']:,}만 · "
                f"추천 컨셉 {r['concept_fit']}", [f"SHP-{r['id']}"]) for r in rows]
    cond = " · ".join(x for x in (concept, f"예산 {budget:,}만 원" if budget else "") if x) or "전체"
    return _answer("answer", lines, note=f"조건: {cond} — 점포마다 심화 리포트로 자세히 확인하세요", route="listing")


ARTICLE = re.compile(r"^제\d+조\s*")


def _head(heading: str) -> str:
    return ARTICLE.sub("", heading).strip(" ()") or heading


# 질문의 의문사·요청 표현 — 근거 판단(어간 겹침)에서 뺀다
QSTOP = {"어떻", "어떤", "얼마", "알려", "뭐야", "있어", "받으", "해야", "하면", "되나", "언제", "누구", "어디", "무엇", "궁금", "기간"}
CATS = ("규정", "약관", "가이드", "통계", "정책", "정보공개서", "매물", "실사")


def stems(text: str) -> set[str]:
    """조사·어미에 흔들리지 않게 한글 어절은 앞 2글자, 영문·숫자는 그대로(점포ID 는 뺀다)."""
    out = set()
    for w in words(text):
        if re.match(r"[가-힣]", w):
            out.add(w[:2])
        elif w not in ("sh",) and not w.isdigit():
            out.add(w)
    return out


def _search(q: str, ids: list[str]) -> dict:
    hits = lake().search(q, "public", ids or None, k=settings.top_k, categories=CATS)
    if ids:      # 점포 질문이어도 규정·약관 답이 있을 수 있다 — 점포 범위 밖 검색 결과도 함께 본다
        seen = {h["chunk_id"] for h in hits}
        extra = lake().search(q, "public", None, k=settings.top_k, categories=("규정", "약관", "가이드", "정책"))   # 다른 점포의 기록은 섞지 않는다
        hits = sorted(hits + [h for h in extra if h["chunk_id"] not in seen],
                      key=lambda h: -h["score"])
    qs = stems(q) - QSTOP - {"그", "이", "점포", "매물", "상권"}
    cover = lambda h: len(qs & stems(h["heading"] + " " + h["text"])) / len(qs) if qs else 0.0
    good = [h for h in hits if h["score"] > 0.02 and cover(h) >= 0.5]       # 근거 판단은 어간 겹침(질문 내용어의 절반 이상)이 맡는다
    lines = [_l(f"{_head(h['heading'])}: {h['text']}", [h["chunk_id"]]) for h in good[:3]]
    for sid in ids[:1]:
        v = shops().get(sid)
        if v:
            from ..domain import districts
            lines.append(_l(f"{sid} {districts().get(v['district'], {}).get('name', '')} {v['pyeong']}평 · 보증금 {v['deposit']:,}만/월세 {v['rent']:,}만 · "
                            f"권리금 {v['keymoney']:,}만.", [f"SHP-{sid}"]))
    if not lines:
        return _answer("no_evidence", [_l("공개된 자료에서 근거를 찾지 못해 답변하지 않았습니다. 추측해서 안내하지 않습니다.")],
                       note="'상담원 연결'이라고 말씀하시면 사람에게 연결해 드려요", route="search")
    return _answer("answer", lines, route="search")
