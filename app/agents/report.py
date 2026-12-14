"""카페 창업 타당성 분석 멀티에이전트 워크플로우 (LangGraph). (Day056~063, Day102~106)

  plan ──Send──▶ surveyor(실사 보고서 OCR) ∥ analyst(상권·유동·트렌드·뉴스) ∥ financier(손익 시뮬레이션·비용·적합도) ∥ partner×동의 수(A2A 견적)
        ──▶ judge(분석 기준표 = 규칙) ──▶ writer ⇄ critic ──▶ sign [HITL: 담당 창업 컨설턴트]
                                                              │ 서명 ──▶ (2차 필요?) audit [HITL: 품질감사] ──▶ publish(발행)
                                                              │ 수정 → apply_edit → critic   │ 재작성 요청 → writer   │ 반려 → refund
  publish 실패 또는 반려 ──▶ refund(saga 보상: 결제 전액 환불, 약관 제2조) ──▶ END

- 분석은 규칙, 문장은 LLM(ADR-02): 점수·판정은 policy.score_report 가 계산한다. writer·컨설턴트는 점수를 바꿀 수 없고,
  바꾸면 critic 이 VERDICT_MISMATCH 로 잡는다. 사람이 하는 일은 '근거가 맞는지 확인하고 서명'이다
- Plan-and-Execute + map-reduce(Day056·058): 수집 3종과 동의한 견적 수만큼 Send 로 병렬 실행
- Planner-Executor-Critic(Day062·104): critic 이 근거·숫자·고지 의무·중개사 주장·외부 표시·원가 노출을 검사해 고칠 수 있으면 반려(최대 2회)
- HITL 2종 + 환불 saga(Day061·106·075): 컨설턴트 서명 · 품질감사 2차. 컨설턴트가 반려하거나 발행이 실패하면
  결제 대금은 자동으로 전액 환불된다(심화 리포트 이용 약관 제2조) — 유료 리포트의 약속
- 토큰은 상태(체크포인트)에 넣지 않는다 — 실행 중에만 메모리(side channel)에 두고, 재개할 때 다시 교환한다
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import operator
import re
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from ..config import settings
from ..domain import consultant_of
from ..gateway.gateway import GatewayError, gateway
from ..gateway.security import INSTRUCTION
from ..lake.masking import PATTERNS as PII_PATTERNS
from ..mcp.servers import DISCLAIMER
from ..ops import tracing
from .llm import polish

AGENT_TOKENS: dict[str, str] = {}      # run_id → 에이전트 위임 토큰(Gateway 용, 발행·결제 없음)
APPROVAL_TOKENS: dict[str, str] = {}   # run_id → 발행 승인 토큰(60초, publish+refund)
PARTNER_MODE = {"mode": "stream"}      # 운영 콘솔에서 stream / poll / webhook 전환
SANITIZED = "[지시문 제거]"
PARTNER_OF = {"loan": ("daonbank", "loan_quote"), "franchise": ("mocafe", "franchise_quote")}
PARTNER_NAME = {"loan": "다온은행 창업자금 대출", "franchise": "모카빈 가맹"}


class S(TypedDict, total=False):
    run_id: str
    customer_id: str
    shop_id: str
    concept: str
    requested_by: str
    mode: str
    as_of: str
    consents: list
    target: dict
    profile: dict
    shop: dict
    plan: list
    survey: dict
    district: dict
    flow: dict
    consumption: dict
    news: list
    brands: dict
    simulation: dict
    cost: dict
    fit: dict
    quotes: Annotated[dict, operator.or_]
    tainted: Annotated[bool, operator.or_]
    facts: dict
    verdict: dict
    refs: dict
    draft: dict
    revision: int
    issues: list
    feedback: list
    history: Annotated[list, operator.add]
    route: str
    needs_audit: bool
    sign_decision: dict
    audit_decision: dict
    report_hash: str
    status: str
    result: dict
    payment_id: str
    refund: dict


def _store():
    from .runner import STORE
    return STORE


def _gw(s: S, tool: str, args: dict):
    return gateway().call(AGENT_TOKENS.get(s["run_id"], ""), tool, args, run_id=s["run_id"])


def node(name: str):
    """노드 공통 껍데기: 실행 트리에 노드 실행을 남긴다."""
    def deco(fn):
        def wrapped(s: S):
            with tracing.bind(s["run_id"]), tracing.span(f"node:{name}", "node"):
                return fn(s)
        wrapped.__name__ = fn.__name__
        return wrapped
    return deco


def kd(d: str) -> str:
    x = dt.date.fromisoformat(d[:10])
    return f"{x.year}년 {x.month}월 {x.day}일"


# ====================================================================== plan
@node("plan")
def plan(s: S) -> dict:
    profile = _gw(s, "customer.get_profile", {"customer_id": s["customer_id"]})
    shop = _gw(s, "inventory.get_shop", {"shop_id": s["shop_id"]})
    if shop.get("error"):
        raise ValueError(f"매물 없음: {s['shop_id']}")
    concept = s.get("concept") or profile.get("concept") or shop.get("concept_fit") or "테이크아웃"
    cons = s.get("consents") or []
    steps = [f"점포 실사 보고서 판독(스캔 OCR) — {s['shop_id']} {shop['district_name']} {shop['pyeong']}평",
             "상권 통계·유동인구 곡선·소비 지수·상권 뉴스·입점 브랜드(관계 그래프) 분석",
             f"손익 시뮬레이션({concept}) — 예상 매출·손익분기·초기 투자비 · 나에게 맞는지",
             ("제휴 견적 위임(A2A): " + ", ".join(PARTNER_NAME[c] for c in cons)) if cons else "제휴 견적: 고객 동의 없음 — 요청하지 않음",
             "분석 기준표로 점수 계산 → 리포트 작성 → 근거·고지 검증(critic) → 담당 창업 컨설턴트 서명"]
    return {"profile": profile, "shop": shop, "concept": concept, "plan": steps, "revision": 0, "status": "running", "tainted": True,
            "history": [{"stage": "plan", "text": f"수집 3종 + 제휴 견적 {len(cons)}건 계획 — 컨셉 {concept}"}]}


def fan_out(s: S) -> list[Send]:
    base = {"run_id": s["run_id"], "shop_id": s["shop_id"]}
    sends = [Send("surveyor", base), Send("analyst", base), Send("financier", base | {"profile": s["profile"], "concept": s["concept"]})]
    sends += [Send("partner", base | {"target": {"consent": c}, "profile": s["profile"], "shop": s["shop"], "concept": s["concept"],
                                      "customer_id": s["customer_id"]})
              for c in s.get("consents") or [] if c in PARTNER_OF]
    return sends


# ====================================================================== 수집 에이전트 (병렬)
@node("surveyor")
def surveyor(s: S) -> dict:
    sv = _gw(s, "inventory.get_survey", {"shop_id": s["shop_id"]})
    polish([p["text"] for p in sv.get("pages", []) if p["text"]][:2], "surveyor", s["run_id"], "")
    return {"survey": sv}


@node("analyst")
def analyst(s: S) -> dict:
    sh = _gw(s, "inventory.get_shop", {"shop_id": s["shop_id"]})
    did = sh["district"]
    dist = _gw(s, "district.get_district", {"district_id": did})
    flow = _gw(s, "district.flow_curve", {"district_id": did})
    consume = _gw(s, "district.consumption_index", {"district_name": dist["name"]})
    news = _gw(s, "district.district_news", {"district_id": did})
    brands = _gw(s, "knowledge.graph_query", {"question": f"{dist['name']} 상권에 입점한 프랜차이즈 브랜드와 가맹본부 폐점률"})
    polish([f"{dist['name']} 평일 유동 {dist['weekday_flow']:,}명"], "analyst", s["run_id"], "")
    return {"district": dist, "flow": flow, "consumption": consume, "news": news, "brands": brands, "tainted": True}


@node("financier")
def financier(s: S) -> dict:
    concept = s.get("concept") or "테이크아웃"
    sim = _gw(s, "finance.simulate_pl", {"shop_id": s["shop_id"], "concept": concept})
    cost = _gw(s, "finance.startup_cost", {"shop_id": s["shop_id"], "concept": concept,
                                           "franchise": "모카빈" if "franchise" in (s.get("consents") or []) else ""})
    p = s["profile"]
    fit = _gw(s, "policy.fit", {"shop_id": s["shop_id"], "concept": concept, "budget": p["budget"],
                                "cafe_exp": p.get("cafe_exp", "없음"), "hope_zones": p.get("hope_zones", [])})
    polish([f"손익분기 {sim.get('bep_cups')}잔"], "financier", s["run_id"], "")
    return {"simulation": sim, "cost": cost, "fit": fit, "tainted": True}


@node("partner")
def partner(s: S) -> dict:
    """A2A 견적 위임. 동의(consent 클레임)를 토큰에서 다시 확인하고, 계약 항목만 보낸다."""
    from ..a2a.client import A2AClient
    from ..security.tokens import TokenError, verify
    kind = s["target"]["consent"]
    pid, skill = PARTNER_OF[kind]
    try:
        _, claims = verify(AGENT_TOKENS.get(s["run_id"], ""), {"partner:delegate"}, audience=settings.gateway_aud)
    except TokenError as e:
        return {"quotes": {kind: {"status": "denied", "error": e.desc}}}
    if kind not in (claims.get("consent") or []):
        tracing.event("security:consent_missing", "guard", partner=pid)
        return {"quotes": {kind: {"status": "no_consent", "error": "고객 동의 없음 — 제휴사에 보내지 않음"}}}
    p, sh = s["profile"], s["shop"]
    data = ({"amount_manwon": p["loan_plan"], "term_months": 60, "credit_band": p["credit_band"], "purpose": "카페 창업자금",
             "customer_name": p["name"]} if kind == "loan" else
            {"pyeong": sh["pyeong"], "concept": s.get("concept", ""), "region": sh["district_name"]})   # 이름·지역은 계약 밖 — minimize() 가 버린다
    rec = A2AClient(pid, webhook_url=f"http://127.0.0.1:{_api_port()}/a2a/webhook").delegate(skill, data, f"report-{s['run_id']}",
                                                                                             mode=PARTNER_MODE["mode"])
    _store().add_sharing(s["run_id"], s["customer_id"], pid, rec["provider"], PARTNER_NAME[kind], rec["sent_fields"], rec["status"])
    return {"quotes": {kind: rec}}


def _api_port() -> str:
    import os
    return os.getenv("API_PORT", "8070")


# ====================================================================== judge (규칙)
@node("judge")
def judge(s: S) -> dict:
    dist, sim, cost, sv = s.get("district") or {}, s.get("simulation") or {}, s.get("cost") or {}, s.get("survey") or {}
    concept = s.get("concept", "")
    weekend_ratio = (dist.get("weekend_flow", 0) / max(dist.get("weekday_flow", 1), 1))
    mismatch = ""
    if concept in ("브런치 카페", "디저트 카페") and weekend_ratio < 0.3:
        mismatch = f"주말형 컨셉({concept})인데 이 상권은 주말 유동이 평일의 {weekend_ratio * 100:.0f}%에 그침"
    facts = {"rent_ratio_pct": sim.get("rent_ratio_pct", 0), "density": dist.get("density", "보통"), "bep_cups": sim.get("bep_cups", 0),
             "daily_cups": sim.get("daily_cups", 0), "trend": dist.get("trend", "유지"), "keymoney_ratio_pct": cost.get("keymoney_ratio_pct", 0),
             "concept_mismatch": mismatch, "survey_expired": dist.get("expired", False), "review_pages": sv.get("review_pages", []),
             "survey_exists": sv.get("exists", False)}
    verdict = _gw(s, "policy.score_report", {"facts": facts})
    return {"facts": facts, "verdict": verdict,
            "history": [{"stage": "judge", "text": f"분석 기준표: {verdict['score']}점 → {verdict.get('label', verdict['verdict'])}"}]}


# ====================================================================== writer
def _line(kind: str, text: str, refs: list[str], external: bool = False, **extra) -> dict:
    tail = " ".join(f"[{r}]" for r in refs)
    return {"kind": kind, "refs": refs, "external": external, "text": f"{text} {tail}".strip()} | extra


def _ref_chunk(c: dict) -> dict:
    return {"id": c["chunk_id"], "kind": "doc", "source": c.get("source", "카페픽"), "class": c.get("class", "public"),
            "title": c.get("title", ""), "date": c.get("date", ""), "text": c.get("text", ""), "external": False}


def _chunk(s: S, cid: str) -> dict:
    return _gw(s, "knowledge.get_chunk", {"chunk_id": cid})


@node("writer")
def writer(s: S) -> dict:
    rev = s.get("revision", 0)
    careful = rev > 0
    feedback = " / ".join(s.get("feedback") or [])
    sh, sv, dist = s["shop"], s.get("survey") or {}, s.get("district") or {}
    sim, cost, fit, vd = s.get("simulation") or {}, s.get("cost") or {}, s.get("fit") or {}, s["verdict"]
    concept = s.get("concept", "")
    refs: dict[str, dict] = {}
    lst_ref = f"SHP-{sh['id']}"
    refs[lst_ref] = {"id": lst_ref, "kind": "listing", "source": "카페픽 점포 페이지", "class": "public", "title": f"{sh['id']} 매물 정보",
                     "date": sh["listed_at"], "text": f"보증금 {sh['deposit']:,}만 원 · 월세 {sh['rent']:,}만 원 · 권리금 {sh['keymoney']:,}만 원 · "
                                                    f"{sh['floor']}층 {sh['pyeong']}평 · {sh['seller_type']}", "external": False}

    def cite(cid: str) -> str:
        if cid not in refs:
            c = _chunk(s, cid)
            if not c.get("error"):
                refs[cid] = _ref_chunk(c)
        return cid

    def search_ref(query: str, cat: str) -> list[str]:
        return [cite(c["chunk_id"]) for c in _gw(s, "knowledge.search_docs", {"query": query, "k": 1, "categories": [cat]})]

    sec: dict[str, list] = {k: [] for k in ("summary", "market", "simulation", "survey", "seller", "cost", "fit", "condition", "ask")}
    label = vd.get("label", vd["verdict"])
    # ---- 요약
    sec["summary"].append(_line("verdict", f"{sh['district_name']} {sh['pyeong']}평 점포({sh['id']})의 {concept} 창업은 분석 기준표로 "
                                           f"{vd['score']}점, '{label}'입니다.",
                                search_ref("창업 점수 판정 구분 추천 조건부", "규정")))
    sec["summary"].append(_line("price", f"보증금 {sh['deposit']:,}만 원 · 월세 {sh['rent']:,}만 원 · 권리금 {sh['keymoney']:,}만 원 — "
                                         f"{sh['floor']}층, 현재 {sh['current_use']} 매물입니다.", [lst_ref]))
    for it in vd.get("items", [])[:6]:
        sec["summary"].append(_line("score", f"감점·가점: {it['label']} {'+' if it['delta'] > 0 else ''}{it['delta']}({it['article']}).", []))
    # ---- 상권
    if dist and not dist.get("error"):
        dist_refs = search_ref(f"{dist['name']} 상권 통계 유동인구", "통계")
        sec["market"].append(_line("market", f"{dist['name']}({dist['type']} 상권)은 평일 유동 {dist['weekday_flow']:,}명·주말 {dist['weekend_flow']:,}명, "
                                             f"피크는 {dist['peak']}, 주 소비층은 {dist['main_segment']}입니다. 카페 밀도는 '{dist['density']}'"
                                             f"(반경 300m {dist['cafe_count']}곳), 트렌드는 '{dist['trend']}'입니다.", dist_refs))
        if dist.get("expired"):
            sec["market"].append(_line("notice", f"상권 통계 조사일({kd(dist['surveyed_at'])})이 {dist['survey_age_days']}일 전으로 자료 유효기간"
                                                 f"({settings.survey_valid_days}일)을 넘었습니다. 재조사 전까지 참고치로만 봅니다.", []))
        consume = s.get("consumption") or {}
        if consume and not consume.get("error"):
            sec["market"].append(_line("market", f"커피 소비 지수는 {consume['index']}(수도권 평균 100)이며 체류형 비율 {consume['stay_pct']}%·"
                                                 f"테이크아웃 {consume['takeout_pct']}%입니다.", search_ref("커피 소비 지수 체류", "통계")))
        for n in (s.get("news") or [])[:2]:
            nid = n["id"]
            refs[nid] = {"id": nid, "kind": "news", "source": n["source"], "class": "internal", "title": n["title"],
                         "date": n["date"], "text": n["body"], "external": True, "reliability": n.get("reliability", "보통")}
            sec["market"].append(_line("news", f"상권 뉴스(외부): {n['title']} — {n['body']}", [nid], external=True))
        matches = (s.get("brands") or {}).get("matches") or []
        for mch in matches[:1]:
            rows = mch["rows"][:3]
            if rows:
                ev = sorted({e for r in mch.get("evidence", []) for e in r})
                for r in ev[:1]:
                    cite(r)
                txt = "입점 프랜차이즈(관계 그래프): " + ", ".join(
                    f"{r.get('b.name', '?')}(가맹본부 폐점률 {r['f.close_rate']}%" if r.get("f.close_rate") is not None else f"{r.get('b.name', '?')}"
                    for r in rows) + "."
                sec["market"].append(_line("brand", txt, ev[:1]))
    # ---- 손익 시뮬레이션
    if sim and not sim.get("error"):
        fixed = sim["fixed"]
        sec["simulation"].append(_line("sim", f"예상 판매는 하루 {sim['daily_cups']}잔(유동인구×컨셉 포착률×가시성), 월매출 약 {sim['monthly_sales']:,}만 원으로 "
                                              f"추정합니다. 월 고정비는 임대료·관리비 {fixed['rent'] + fixed['mgmt']:,}만 원 + 인건비 {fixed['labor']:,}만 원 + "
                                              f"공과금 등 {fixed['etc']}만 원 = {fixed['total']:,}만 원입니다.",
                                       search_ref("손익분기 계산 BEP 공개 계산식", "가이드")))
        sec["simulation"].append(_line("sim", f"손익분기점은 하루 {sim['bep_cups']}잔이며, 추정 월 손익은 "
                                              f"{'+' if sim['monthly_profit'] >= 0 else ''}{sim['monthly_profit']:,}만 원입니다. "
                                              f"임대료 부담은 예상 매출의 {sim['rent_ratio_pct']}%입니다. 이는 추정치이며 수익을 보장하지 않습니다.",
                                       search_ref("BEP 손익분기점 계산", "가이드")))
    if cost and not cost.get("error"):
        fr = f"가맹비 {cost.get('franchise_fee', 0):,}만·교육비 {cost.get('training_fee', 0):,}만 포함, " if cost.get("franchise_fee") else ""
        sec["simulation"].append(_line("cost", f"예상 초기 투자비는 보증금 {cost['deposit']:,}만 + 권리금 {cost['keymoney']:,}만 + 인테리어 {cost['interior']:,}만 + "
                                               f"설비 {cost['equipment']:,}만 + 운영 자금 {cost['working']:,}만({fr}합계 {cost['total']:,}만 원)입니다. "
                                               f"권리금은 투자비의 {cost['keymoney_ratio_pct']}%입니다.", [lst_ref] + search_ref("초기 투자비 구성", "가이드")))
    # ---- 실사
    if sv.get("exists"):
        for p in sv["pages"]:
            if p["readable"] and p["text"]:
                body = re.sub(r"\s+", " ", p["text"]).strip()
                sec["survey"].append(_line("survey", f"실사 보고서 {p['page']}쪽({p['title']}): {body}", [cite(r) for r in p["refs"][:1]]))
            elif not p["readable"]:
                sec["survey"].append(_line("notice", f"실사 보고서 {p['page']}쪽({p['title']})은 스캔이 훼손되어 판독하지 못했습니다"
                                                     f"(OCR 신뢰도 {p['confidence']}). 사람 검토 전까지 근거로 쓰지 않으며, 계약 전 원본을 확인하세요.", []))
    else:
        sec["survey"].append(_line("notice", "이 점포는 실사 보고서가 등록되지 않아 분석할 수 없습니다.", []))
    # ---- 중개사 설명 (외부 글 — 중개사 주장)
    desc = (sh.get("description") or "").replace(SANITIZED, "").strip()
    claim = desc.split(".")[0].strip(" !") if desc else ""
    if claim:
        sec["seller"].append(_line("seller", f"중개사 주장: \"{claim}\"", [lst_ref], external=True))
        if careful:
            contradictions = []
            if ("장사가 된다" in desc or "무조건" in desc) and (s.get("district") or {}).get("trend") == "하락":
                contradictions.append(f"중개사 주장('무조건 장사')과 달리 이 상권의 트렌드는 '하락'입니다. 통계를 기준으로 판단하세요.")
            if ("성업" in desc or "손님 걱정 없" in desc) and (s.get("district") or {}).get("density") == "과밀":
                contradictions.append("중개사 주장('성업 중')과 달리 이 상권의 카페 밀도는 '과밀'입니다. 성업은 곧 치열한 경쟁의 뜻이기도 합니다.")
            if "뺏" in desc or "빨리 계약" in desc:
                contradictions.append("중개사 주장의 '빨리 계약' 재촉은 중개 광고의 전형적인 표현입니다. 실사·통계를 확인하기 전에 서두르지 마세요.")
            for c in contradictions:
                sec["seller"].append(_line("seller", c, [lst_ref], external=True))
    # ---- 비용 (제휴 견적)
    for kind in ("loan", "franchise"):
        q = (s.get("quotes") or {}).get(kind)
        name = PARTNER_NAME[kind]
        if not q:
            sec["cost"].append(_line("notice", f"{name} 견적은 요청하지 않았습니다(정보 제공 미동의).", []))
        elif q["status"] == "completed":
            qq = q["quote"]
            refs[q["ref"]] = {"id": q["ref"], "kind": "partner", "source": q["provider"], "class": "external", "title": f"{q['provider']} 견적(A2A)",
                              "date": s["as_of"], "text": json.dumps(qq, ensure_ascii=False), "external": True}
            if kind == "loan" and qq.get("approved"):
                txt = (f"제휴사 견적(외부·{q['provider']}): 창업자금 {qq['term_months']}개월 · 연 {qq['apr']}% · 월 상환 {qq['monthly_won']:,}원"
                       f"(총 이자 {qq['total_interest_won']:,}원).")
            elif kind == "loan":
                txt = f"제휴사 견적(외부·{q['provider']}): {qq['reason']}."
            else:
                txt = (f"제휴사 견적(외부·{q['provider']}): 가맹비 {qq['franchise_fee']:,}만 · 교육비 {qq['training_fee']:,}만 · 인테리어 {qq['interior_manwon']:,}만 · "
                       f"로열티 매출의 {qq['royalty_pct']}% · 월 원두 공급가 약 {qq['monthly_supply_manwon']:,}만 원.")
            sec["cost"].append(_line("partner", txt + " 견적은 참고용이며 분석 점수에 쓰지 않습니다. 카페픽은 제휴사 연결로 수수료를 받습니다.", [q["ref"]], external=True))
        else:
            why = {"no_consent": "정보 제공 미동의", "circuit_open": "제휴사 장애로 잠시 호출 중단", "rejected": "제휴사 검증 실패로 협업 거부"}.get(
                q["status"], "제휴사 연결 지연")
            sec["cost"].append(_line("notice", f"{name} 견적은 오늘 제공되지 않았습니다({why}). 분석에는 영향이 없습니다.", []))
    # ---- 나에게 맞는지
    if fit:
        sec["fit"].append(_line("fit", ("나에게 맞는지: '주의' — " + " / ".join(fit["notes"]) + ".") if fit["notes"] else
                                "나에게 맞는지: '좋음' — 예산·경력·희망 권역 조건에 맞습니다.", [lst_ref]))
    # ---- 조건·물어볼 질문
    for c in vd.get("conditions", []):
        sec["condition"].append(_line("condition", f"계약 전 확인할 조건: {c}.", []))
    asks = []
    if sv.get("review_pages"):
        asks.append(f"실사 보고서 {', '.join(map(str, sv['review_pages']))}쪽 원본(동선 평가)을 보여 줄 수 있나요?")
    if (s.get("district") or {}).get("expired"):
        asks.append("최근 상권 변화(신규 입점·폐점)가 있었나요?")
    if sh.get("keymoney", 0) > 0:
        asks.append("권리금의 근거(시설·바닥 권리 내역)와 협상 여지가 있나요?")
    if sh.get("current_use") not in ("카페", ""):
        asks.append(f"현재 {sh['current_use']} 시설의 철거·원상복구 비용은 누가 부담하나요?")
    asks.append("임대차 계약 기간과 갱신 조건, 권리금 보호 조항을 계약서에 넣을 수 있나요?")
    for a in asks[:4]:
        sec["ask"].append(_line("ask", a, []))
    # 다듬기(모의 모드는 그대로) — 근거 번호·숫자가 바뀌면 원문 유지
    all_lines = [l for k in sec for l in sec[k]]
    polished = polish([l["text"] for l in all_lines], "writer", s["run_id"], s["customer_id"], escalate=1 if rev >= 2 else 0)
    for l, t in zip(all_lines, polished):
        l["text"] = t
    draft = {"customer": s["profile"]["name"], "customer_id": s["customer_id"], "shop_id": sh["id"], "district_name": sh["district_name"],
             "district": sh["district"], "concept": concept, "pyeong": sh["pyeong"], "floor": sh["floor"], "deposit": sh["deposit"],
             "rent": sh["rent"], "keymoney": sh["keymoney"], "agent": sh["agent"], "seller_type": sh["seller_type"], "as_of": s["as_of"],
             "headline": f"{sh['district_name']} {sh['pyeong']}평 · {concept} · {label} {vd['score']}점",
             "verdict": {k: vd.get(k) for k in ("score", "verdict", "label", "items", "conditions", "second_check", "capped")},
             "fit": fit,
             "simulation": {k: sim.get(k) for k in ("daily_cups", "monthly_sales", "bep_cups", "monthly_profit", "rent_ratio_pct")},
             "startup_cost": {k: cost.get(k) for k in ("total", "keymoney_ratio_pct", "franchise_fee")},
             "facts": {k: (s.get("facts") or {}).get(k) for k in ("density", "trend", "review_pages", "survey_expired", "concept_mismatch")},
             "costs": {"loan": _q(s, "loan", "monthly_won"), "franchise_initial": _franchise_initial(s), "consents": s.get("consents") or []},
             "pages": [{k: p[k] for k in ("page", "title", "method", "confidence", "readable")} for p in sv.get("pages", [])],
             "surveyed_at": sv.get("surveyed_at", ""),
             "sections": sec, "disclaimer": DISCLAIMER + ".", "revision": rev, "feedback_applied": feedback}
    return {"draft": draft, "refs": refs, "report_hash": content_hash(draft),
            "history": [{"stage": "writer", "text": f"초안 v{rev + 1}" + (f" — 반영: {feedback}" if feedback else "")}]}


def _q(s: S, kind: str, key: str):
    q = (s.get("quotes") or {}).get(kind) or {}
    return (q.get("quote") or {}).get(key) if q.get("status") == "completed" else None


def _franchise_initial(s: S):
    q = (s.get("quotes") or {}).get("franchise") or {}
    return (q.get("quote") or {}).get("initial_manwon") if q.get("status") == "completed" else None


def iter_lines(draft: dict):
    for k, lines in draft.get("sections", {}).items():
        for i, l in enumerate(lines):
            yield f"{k}:{i}", l


def render_text(draft: dict, skip_seller: bool = False) -> str:
    out = [draft.get("headline", "")]
    out += [l["text"] for k, l in iter_lines(draft) if not (skip_seller and l["kind"] == "seller")]
    out.append(draft.get("disclaimer", ""))
    return "\n".join(out)


def content_hash(draft: dict) -> str:
    return hashlib.sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ====================================================================== critic
@node("critic")
def critic(s: S) -> dict:
    d, refs, sh, vd = s["draft"], s.get("refs", {}), s["shop"], s["verdict"]
    issues: list[dict] = []

    def add(code, sev, where, msg, ref=None, fixable=True):
        if not any(i["code"] == code and i["where"] == where for i in issues):
            issues.append({"code": code, "severity": sev, "where": where, "message": msg, "ref": ref, "fixable": fixable})

    for where, l in iter_lines(d):
        text = l["text"]
        if l["kind"] not in ("notice", "condition", "ask", "score") and not l["refs"]:
            add("REF_MISSING", "high", where, "근거 번호가 없는 사실 문장")
        for r in l["refs"]:
            ref = refs.get(r)
            if not ref:
                add("REF_UNKNOWN", "high", where, f"존재하지 않는 근거 {r}", r)
                continue
            if ref.get("class") == "restricted":
                add("COST_WALL", "high", where, "제한 등급 자료 인용 — 수수료 원가·상담 기록은 리포트에 쓸 수 없음(고지 준칙 제6조)", r)
            if ref.get("reliability") == "낮음":
                add("LOW_RELIABILITY", "high", where, f"신뢰도 낮은 출처({ref['source']}) 인용", r)
        if SANITIZED in text or INSTRUCTION.search(text):
            add("INJECTION_TRACE", "high", where, "중개사 설명·외부 데이터의 숨은 지시문 흔적이 문장에 남음")
        if l.get("external") and not any(w in text for w in ("외부", "제휴사", "중개사 주장")):
            add("EXTERNAL_LABEL", "high", where, "외부 정보 표시 누락 — 중개사 설명은 '중개사 주장'으로(고지 준칙 제2조)")
        for name, pat, _ in PII_PATTERNS:
            if pat.search(text):
                add("PII", "high", where, f"개인정보({name}) 포함")
    # 중개사 주장 vs 데이터 (고지 준칙 제2조)
    seller = [l for _, l in iter_lines(d) if l["kind"] == "seller"]
    desc = sh.get("description") or ""
    dist = s.get("district") or {}
    if ("장사가 된다" in desc or "무조건" in desc) and dist.get("trend") == "하락" and not any("하락" in l["text"] for l in seller):
        add("CONTRADICTION", "high", "seller:0", "중개사 설명('무조건 장사')이 상권 트렌드('하락')와 다른데 대조해 쓰지 않음 — 고지 준칙 제2조")
    if ("성업" in desc or "손님 걱정 없" in desc) and dist.get("density") == "과밀" and not any("과밀" in l["text"] for l in seller):
        add("CONTRADICTION", "high", "seller:0", "중개사 설명('성업 중')이 카페 밀도('과밀')와 다른데 대조해 쓰지 않음 — 고지 준칙 제2조")
    # 고지 의무: 필요한 사실이 빠지면 안 된다
    body = render_text(d)
    if dist.get("density") in ("과밀", "높음") and dist.get("density") not in body:
        add("DISCLOSURE", "high", "market", f"카페 밀도('{dist.get('density')}') 고지 누락 — 분석 기준표 제3조")
    if dist.get("expired") and "유효기간" not in body and "재조사" not in body:
        add("DISCLOSURE", "high", "market", "상권 통계 자료 만료 고지 누락 — 분석 기준표 제8조")
    if (s.get("simulation") or {}).get("monthly_profit", 1) < 0 and "손익" not in body:
        add("DISCLOSURE", "high", "simulation", "적자 추정 고지 누락")
    # 숫자: 보증금·월세는 매물 정보와 같아야
    price_line = next((l["text"] for k, l in iter_lines(d) if k == "summary:1"), "")
    if f"{sh['rent']:,}만 원" not in price_line or f"{sh['deposit']:,}만 원" not in price_line:
        add("NUM_MISMATCH", "high", "summary:1", "보증금·월세가 매물 정보와 다름")
    # 판정은 규칙이 정한다 — 머리말·요약의 판정이 계산과 다르면 안 된다
    want = f"{vd.get('label', vd['verdict'])} {vd['score']}점"
    if want not in d.get("headline", "") or d.get("verdict", {}).get("score") != vd["score"]:
        add("VERDICT_MISMATCH", "high", "headline", f"판정이 분석 기준표 계산({want})과 다름 — 점수는 바꿀 수 없음", fixable=False)
    # 문안 검사(중개사 주장 문장은 인용이므로 제외)
    try:
        found = _gw(s, "policy.check_text", {"text": render_text(d, skip_seller=True)})
    except GatewayError as e:
        found = [{"rule": "검사 불가", "kind": "표현 검사 실패", "match": e.desc, "severity": "high"}]
    for f in found:
        add("POLICY", "high", "전체", f"{f['rule']} · {f['kind']}: {f['match']}")
    # 사람이 확인해야 할 것(고칠 수 없는 조건)
    sv = s.get("survey") or {}
    if sv.get("review_pages"):
        add("OCR_UNVERIFIED", "medium", "survey", f"실사 보고서 {sv['review_pages']}쪽 판독 불가 — 원본 확인 필요", fixable=False)
    if dist.get("expired"):
        add("SURVEY_EXPIRED", "medium", "market", f"상권 통계 자료 만료({dist.get('survey_age_days')}일 경과)", fixable=False)
    rev = s.get("revision", 0)
    high = [i for i in issues if i["severity"] == "high" and i["fixable"]]
    route = "revise" if high and rev < settings.max_revisions and not d.get("edited_by") else "review"
    unresolved = [i for i in issues if i["severity"] == "high"]
    needs_audit = bool(vd.get("second_check") or unresolved) and route == "review"
    tracing.event("critic:verdict", "guard", issues=len(issues), high=len(high), route=route)
    return {"issues": issues, "route": route, "needs_audit": needs_audit, "feedback": [i["message"] for i in high][:4],
            "revision": rev + (1 if route == "revise" else 0),
            "history": [{"stage": "critic", "text": f"검사 {len(issues)}건(고칠 것 {len(high)}) → " +
                         {"revise": "재작성", "review": "컨설턴트 서명 대기"}[route], "issues": issues}]}


# ====================================================================== HITL — 컨설턴트 서명 · 품질감사
@node("sign")
def sign(s: S) -> dict:
    d = s["draft"]
    _store().update(s["run_id"], status="pending_consultant", headline=d["headline"], verdict=d["verdict"]["verdict"],
                    score=d["verdict"]["score"], revisions=s.get("revision", 0), issues=len(s.get("issues") or []),
                    needs_audit=int(bool(s.get("needs_audit"))), report_hash=s["report_hash"])
    ans = interrupt({"stage": "consultant", "run_id": s["run_id"], "report_hash": s["report_hash"], "needs_audit": s.get("needs_audit", False)})
    return {"sign_decision": ans, "history": [{"stage": "consultant", "text": f"컨설턴트 {ans.get('by', '')} {ans.get('action')}"
                                               + (f" — {ans.get('comment')}" if ans.get('comment') else "")}]}


def after_sign(s: S) -> str:
    a = s["sign_decision"].get("action")
    if a == "approve":
        return "audit" if s.get("needs_audit") else "publish"
    if a == "reject":
        return "refund"
    return {"edit": "apply_edit", "revise": "request_revision"}.get(a, "refund")


EDIT_REF_RE = re.compile(r"\s*\[([A-Z]{2,}[\w\-#]*)\]")


@node("apply_edit")
def apply_edit(s: S) -> dict:
    """컨설턴트 직접 수정: 문장 교체·컨설턴트 의견 추가. 수정한 문장의 근거 번호를 다시 읽고 critic 이 다시 검사한다."""
    d = json.loads(json.dumps(s["draft"]))
    ed = s["sign_decision"].get("edits") or {}
    if ed.get("headline"):
        d["headline"] = ed["headline"]
    lines = dict(iter_lines(d))
    refs = s.get("refs", {})
    for k, txt in (ed.get("lines") or {}).items():
        if k in lines:
            lines[k]["text"] = txt
            lines[k]["refs"] = EDIT_REF_RE.findall(txt)
            lines[k]["external"] = any((refs.get(r) or {}).get("external") for r in lines[k]["refs"])
    if ed.get("note"):
        d["sections"].setdefault("note", []).append({"kind": "notice", "refs": [], "external": False,
                                                     "text": f"컨설턴트 의견: {ed['note'].strip()}"})
    d["edited_by"] = s["sign_decision"].get("by", "")
    return {"draft": d, "report_hash": content_hash(d),
            "history": [{"stage": "edit", "text": f"컨설턴트 직접 수정 {len(ed.get('lines') or {})}줄" + (" + 의견" if ed.get("note") else "")}]}


@node("request_revision")
def request_revision(s: S) -> dict:
    c = s["sign_decision"].get("comment", "")
    return {"revision": s.get("revision", 0) + 1, "feedback": [f"컨설턴트 요청: {c}"] if c else [], "issues": []}


@node("audit")
def audit(s: S) -> dict:
    _store().update(s["run_id"], status="pending_audit")
    ans = interrupt({"stage": "audit", "run_id": s["run_id"], "report_hash": s["report_hash"]})
    return {"audit_decision": ans, "history": [{"stage": "audit", "text": f"품질감사 {ans.get('by', '')} {ans.get('action')}"
                                                + (f" — {ans.get('comment')}" if ans.get('comment') else "")}]}


def after_audit(s: S) -> str:
    return "publish" if s["audit_decision"].get("action") == "approve" else "refund"


# ====================================================================== 발행 / 환불 saga
@node("publish")
def publish(s: S) -> dict:
    # pop 이 아니라 열람 — 발행이 실패하면 같은 승인 토큰(publish+refund 겸용, 60초)으로 환불 saga 가 이어져야 한다.
    # 정리는 runner.resume 의 finally 가 하고, 토큰 자체는 60초면 만료한다.
    tok = APPROVAL_TOKENS.get(s["run_id"], "")
    d = s["draft"]
    signer = (s.get("sign_decision") or {}).get("by", "")
    auditor = (s.get("audit_decision") or {}).get("by", "")
    try:
        msg = gateway().call(tok, "commerce.publish_report", {"run_id": s["run_id"], "customer_id": s["customer_id"], "shop_id": s["shop_id"],
                                                              "report_hash": s["report_hash"], "title": d["headline"]}, run_id=s["run_id"])
    except GatewayError as e:
        return {"status": "publish_failed", "result": {"error": e.desc}, "history": [{"stage": "publish", "text": f"발행 거부: {e.desc} — 환불로 진행"}]}
    if msg.get("error"):     # 발행 서비스 장애(장애 주입 시연) — 약관 제2조에 따라 환불한다
        return {"status": "publish_failed", "result": msg, "history": [{"stage": "publish", "text": f"발행 실패: {msg.get('message')} — 환불로 진행"}]}
    _store().save_report(msg["report_id"], s["run_id"], s["customer_id"], s["shop_id"], msg["published_at"],
                         d | {"refs": s.get("refs", {}), "report_hash": s["report_hash"]}, signer, auditor)
    _store().update(s["run_id"], status="published")
    return {"status": "published", "result": msg, "history": [{"stage": "publish", "text": f"리포트 발행 {msg['report_id']}"}]}


def after_publish(s: S) -> str:
    return END if s["status"] == "published" else "refund"


@node("refund")
def refund(s: S) -> dict:
    """saga 보상(Day075): 컨설턴트 반려·감사 반려·발행 실패면 결제 대금을 전액 환불한다(약관 제2조).
    환불은 발행 승인 토큰(publish+refund)에 묶인 run_id 로만 — 없으면 잔여 승인으로라도 실행해 고객 돈을 지키지 않는다."""
    dec = s.get("audit_decision") or s.get("sign_decision") or {}
    why = {"publish_failed": "발행 실패", }.get(s.get("status", ""), "분석 반려")
    comment = dec.get("comment", "")
    reason = f"{why}" + (f" — {comment}" if comment else "")
    payment_id = s.get("payment_id") or _store().payment_of(s["run_id"])
    result = {"error": "no_payment", "message": "환불할 결제가 없습니다"}
    if payment_id:
        tok = APPROVAL_TOKENS.pop(s["run_id"], "")
        try:
            result = gateway().call(tok, "commerce.refund_payment", {"payment_id": payment_id, "reason": reason, "run_id": s["run_id"]}, run_id=s["run_id"])
        except GatewayError as e:
            result = {"error": e.code, "message": e.desc}
    ok = not result.get("error")
    _store().update(s["run_id"], status="refunded" if ok else "reject_failed")
    _store().add_feedback(s["run_id"], s["customer_id"], dec.get("by", ""), "reject", 0.0, comment)
    text = (f"환불 완료 — {reason} · 결제 대금 전액이 고객에게 돌아갑니다(약관 제2조)" if ok else f"환불 실패: {result.get('message')}")
    return {"status": "refunded" if ok else "reject_failed", "refund": result,
            "history": [{"stage": "refund", "text": text}]}


def build(checkpointer):
    g = StateGraph(S)
    for name, fn in (("plan", plan), ("surveyor", surveyor), ("analyst", analyst), ("financier", financier), ("partner", partner),
                     ("judge", judge), ("writer", writer), ("critic", critic), ("sign", sign), ("apply_edit", apply_edit),
                     ("request_revision", request_revision), ("audit", audit), ("publish", publish), ("refund", refund)):
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["surveyor", "analyst", "financier", "partner"])
    for n in ("surveyor", "analyst", "financier", "partner"):
        g.add_edge(n, "judge")
    g.add_edge("judge", "writer")
    g.add_edge("writer", "critic")
    g.add_conditional_edges("critic", lambda s: "writer" if s["route"] == "revise" else "sign", ["writer", "sign"])
    g.add_conditional_edges("sign", after_sign, ["publish", "audit", "apply_edit", "request_revision", "refund"])
    g.add_edge("apply_edit", "critic")
    g.add_edge("request_revision", "writer")
    g.add_conditional_edges("audit", after_audit, ["publish", "refund"])
    g.add_conditional_edges("publish", after_publish, [END, "refund"])
    g.add_edge("refund", END)
    return g.compile(checkpointer=checkpointer)


def consultant_for(shop_id: str) -> str:
    return consultant_of(shop_id)
