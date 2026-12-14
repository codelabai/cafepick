"""사내 MCP 서버 7종 — 지식·점포·상권·재무·정책·고객·커머스. (Day065 MCP, Day067 보안, Day095 설계)

모든 자원 접근은 이 서버들의 Tool 을 통해서만 일어난다. 에이전트·화면은 파일·DB 를 직접 읽지 않는다.
Gateway 가 Tool 마다 scope·위험도·승인 정책을 붙이고, commerce.publish(발행)·commerce.charge(결제)만
사람의 승인 토큰이 필요한 high-risk 다.

- knowledge  Knowledge Lake 검색·문서·그래프 질의 (분류 필터는 서버 안에서 강제)
- inventory  점포 매물·실사 보고서 OCR 상태
- district   상권 통계·유동인구 곡선·소비 지수·브랜드 입점·뉴스 (외부 원천 — 정화 대상)
- finance    창업 비용·매출 추정·손익분기·월 손익 시뮬레이션 (공개 계산식)
- policy     분석 기준표 점수 계산·리포트 표현 검사·적합도
- customer   고객 프로필 — 판정에 필요한 항목만(연락처·이메일은 절대 안 나감)
- commerce   주문·결제·발행·환불 — 유일하게 되돌릴 수 없는 일을 하는 서버
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import datetime as dt
import hashlib
import json
import threading
from functools import lru_cache
from pathlib import Path

from mcp import types
from mcp.client import Client
from mcp.server.mcpserver import MCPServer

from ..config import settings

knowledge = MCPServer("knowledge")
inventory = MCPServer("inventory")
district = MCPServer("district")
finance = MCPServer("finance")
policy = MCPServer("policy")
customer = MCPServer("customer")
commerce = MCPServer("commerce")
SERVERS = {s.name: s for s in (knowledge, inventory, district, finance, policy, customer, commerce)}
_lock = threading.Lock()


# ---------------------------------------------------------------- knowledge (Knowledge Lake)
@lru_cache(maxsize=1)
def _lake():
    from ..lake.runtime import lake
    return lake()


def today() -> dt.date:
    return settings.today


@knowledge.tool(annotations=types.ToolAnnotations(title="문서 검색", readOnlyHint=True))
def search_docs(query: str, entities: list[str] | None = None, max_class: str = "public", k: int = 4,
                categories: list[str] | None = None) -> list[dict]:
    """Knowledge Lake 검색. 분류 필터가 먼저 적용되어 제한 문서의 존재가 새지 않는다."""
    return _lake().search(query, max_class, entities, k, tuple(categories) if categories else None)


@knowledge.tool(annotations=types.ToolAnnotations(title="문서 청크 열람", readOnlyHint=True))
def get_chunk(chunk_id: str, max_class: str = "public") -> dict:
    from ..domain import CLASS_RANK
    c = _lake().get(chunk_id)
    if not c or CLASS_RANK[c.cls] > CLASS_RANK[max_class]:
        return {"error": "not_found"}
    return c.to_dict(_lake().today)


@knowledge.tool(annotations=types.ToolAnnotations(title="관계 그래프 질의", readOnlyHint=True))
def graph_query(question: str, max_class: str = "public") -> dict:
    """자연어 질문을 Text2Cypher 로 그래프에 묻는다. 근거 청크가 열람 등급 밖이면 행이 숨겨진다."""
    from ..graph.cypher import run, text2cypher
    out = []
    for intent, cy, params in text2cypher(question):
        r = run(_lake().graph, cy, params, role=max_class)
        if r.rows and not r.error:
            out.append({"intent": intent, "cypher": cy, "rows": r.rows, "evidence": r.evidence, "paths": r.paths})
    return {"matches": out, "entities": _lake().graph.find_entities_in(question) if _lake().graph else []}


@knowledge.tool(annotations=types.ToolAnnotations(title="문서 목록", readOnlyHint=True))
def documents(max_class: str) -> str:
    rows = _lake().documents(max_class)
    return json.dumps(rows, ensure_ascii=False)


@knowledge.tool(annotations=types.ToolAnnotations(title="리포트 문체 참고", readOnlyHint=True))
def report_style(customer_name: str) -> str:
    return (f"{customer_name} 고객님께 드리는 분석 리포트 — 정중한 해요체, 숫자는 정확하게, "
            "단정하지 않고 조건과 근거를 함께 제시")


# ---------------------------------------------------------------- inventory (점포 매물·실사)
def shops() -> dict[str, dict]:
    from ..domain import shops as _s
    return _s()


def _card(s: dict) -> dict:
    from ..domain import districts
    d = districts()[s["district"]]
    return {"id": s["id"], "district": s["district"], "district_name": d["name"], "floor": s["floor"], "pyeong": s["pyeong"],
            "deposit": s["deposit"], "rent": s["rent"], "keymoney": s["keymoney"], "current_use": s["current_use"],
            "interior": s["interior"], "visibility": s["visibility"], "parking": s["parking"], "listed_at": s["listed_at"],
            "agent": s["agent"], "concept_fit": s["concept_fit"], "certified": s["certified"], "seller_type": s["seller_type"],
            "survey": s.get("survey", False), "description": s["description"]}


@inventory.tool(annotations=types.ToolAnnotations(title="점포 검색", readOnlyHint=True))
def search_shops(district_id: str = "", concept: str = "", max_rent: int = 0, max_total: int = 0,
                 zone: str = "") -> list[dict]:
    """조건에 맞는 점포 매물. 월세·초기비용(보증금+권리금) 상한, 상권·컨셉·권역 필터."""
    from ..domain import districts
    out = []
    for s in sorted(shops().values(), key=lambda x: x["rent"]):
        d = districts()[s["district"]]
        if district_id and s["district"] != district_id:
            continue
        if zone and d["zone"] != zone:
            continue
        if concept and concept not in s["concept_fit"]:
            continue
        if max_rent and s["rent"] > max_rent:
            continue
        if max_total and (s["deposit"] + s["keymoney"]) > max_total:
            continue
        out.append(_card(s))
    return out


@inventory.tool(annotations=types.ToolAnnotations(title="점포 상세", readOnlyHint=True))
def get_shop(shop_id: str) -> dict:
    s = shops().get(shop_id)
    return _card(s) if s else {"error": "not_found"}


@inventory.tool(annotations=types.ToolAnnotations(title="실사 보고서 상태", readOnlyHint=True))
def get_survey(shop_id: str) -> dict:
    """점포 실사 보고서의 페이지별 OCR 상태와 판독된 본문. 판독 불가 페이지는 사람 검토 전까지 근거로 쓸 수 없다."""
    lake = _lake()
    scan = lake.scans.get(shop_id)
    if not scan:
        return {"shop_id": shop_id, "exists": False, "pages": []}
    pages = []
    for p in scan["pages"]:
        row = {"page": p["page"], "title": p["title"], "method": p["method"], "confidence": p["confidence"],
               "readable": p["method"] != "needs_review", "refs": p.get("chunk_ids", [])[:1], "text": ""}
        if row["readable"] and p.get("chunk_ids"):
            c = lake.get(p["chunk_ids"][0])
            if c:
                row["text"] = c.text
        pages.append(row)
    age = (today() - dt.date.fromisoformat(scan.get("surveyed_at") or today().isoformat())).days
    return {"shop_id": shop_id, "exists": True, "surveyed_at": scan.get("surveyed_at", ""), "pages": pages,
            "review_pages": [p["page"] for p in pages if not p["readable"]]}


# ---------------------------------------------------------------- district (상권 원천 데이터 — 외부, 정화 대상)
def districts() -> dict[str, dict]:
    from ..domain import districts as _d
    return _d()


@district.tool(annotations=types.ToolAnnotations(title="상권 통계", readOnlyHint=True))
def get_district(district_id: str) -> dict:
    """유동인구·임대료·공실률·카페 밀도·트렌드와 조사일. 조사일이 90일을 넘으면 만료다."""
    d = districts().get(district_id)
    if not d:
        return {"error": "not_found"}
    age = (today() - dt.date.fromisoformat(d["surveyed_at"])).days
    return {k: v for k, v in d.items() if k != "hourly_curve"} | {"survey_age_days": age, "expired": age > settings.survey_valid_days}


@district.tool(annotations=types.ToolAnnotations(title="유동인구 시간대 곡선", readOnlyHint=True))
def flow_curve(district_id: str) -> dict:
    d = districts().get(district_id)
    if not d:
        return {"error": "not_found"}
    return {"district_id": district_id, "name": d["name"], **d["hourly_curve"]}


@district.tool(annotations=types.ToolAnnotations(title="커피 소비 지수", readOnlyHint=True))
def consumption_index(district_name: str) -> dict:
    """지역별 커피 소비 지수·체류/테이크아웃 비율(리서치팀 원천)."""
    path = settings.data_dir / "raw" / "trend" / "consumption_index.csv"
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        region, idx, spend, stay, takeout = line.split(",")
        if region == district_name:
            return {"region": region, "index": int(idx), "monthly_spend": int(spend), "stay_pct": int(stay), "takeout_pct": int(takeout)}
    return {"error": "not_found"}


@district.tool(annotations=types.ToolAnnotations(title="상권 뉴스", readOnlyHint=True))
def district_news(district_id: str = "") -> list[dict]:
    path = settings.data_dir / "raw" / "news" / "news.jsonl"
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if district_id:
        rows = [r for r in rows if district_id in r.get("districts", [])]
    return rows


@district.tool(annotations=types.ToolAnnotations(title="중개사 매물 설명(외부)", readOnlyHint=True))
def agent_description(shop_id: str) -> dict:
    """공인중개사가 올린 광고 문구 — 외부 글이다. 정화되지 않은 원문이며 '중개사 주장'으로만 인용해야 한다."""
    s = shops().get(shop_id)
    if not s:
        return {"error": "not_found"}
    return {"shop_id": shop_id, "agent": s["agent"], "description": s["description"], "external": True}


# ---------------------------------------------------------------- finance (창업 비용·손익 시뮬레이션 — 공개 계산식)
# 컨셉×상권유형 포착률(%): 지나는 유동인구 중 하루 몇 %가 손님이 되는가 (리서치팀 추정, 가상)
CAPTURE = {
    "테이크아웃": {"오피스": 0.26, "대학가": 0.19, "주거": 0.10, "문화": 0.08, "복합": 0.17},
    "브런치 카페": {"오피스": 0.06, "대학가": 0.10, "주거": 0.19, "문화": 0.12, "복합": 0.12},
    "디저트 카페": {"오피스": 0.08, "대학가": 0.14, "주거": 0.14, "문화": 0.17, "복합": 0.14},
    "스페셜티 바": {"오피스": 0.10, "대학가": 0.12, "주거": 0.08, "문화": 0.19, "복합": 0.10},
}
VISIBILITY = {"좋음": 1.0, "보통": 0.85, "나쁨": 0.65}
INTERIOR_PER_PYEONG = {"테이크아웃": 170, "브런치 카페": 300, "디저트 카페": 250, "스페셜티 바": 280}   # 만원/평
EQUIPMENT = {"테이크아웃": 1800, "브런치 카페": 3400, "디저트 카페": 2800, "스페셜티 바": 3200}          # 만원
PAYMENT_FEE = 0.03          # 결제 수수료율(변동비)
MGMT_PER_PYEONG = 2         # 공통 관리비 만원/평
OWNER_LABOR = 250           # 오너 1인 인건비(만원/월)
EXTRA_LABOR_CUPS = 50       # 이 판매량을 넘으면 파트타임 추가
EXTRA_LABOR_RATE = 1.6      # 초과 잔당 만원/월


def concepts() -> dict:
    from ..domain import concepts as _c
    return _c()


def _avg_flow(d: dict) -> float:
    return (d["weekday_flow"] * 5 + d["weekend_flow"] * 2) / 7


def sales_estimate(shop_id: str, concept: str) -> dict:
    s, d = shops()[shop_id], districts()[shops()[shop_id]["district"]]
    price, cost_ratio, *_ = concepts()[concept]
    capture = CAPTURE[concept][d["type"]]
    cups = round(_avg_flow(d) * capture / 100 * VISIBILITY[s["visibility"]])
    monthly_sales = round(cups * 30 * price / 10000)          # 만원
    return {"shop_id": shop_id, "concept": concept, "daily_cups": cups, "avg_price": price, "cost_ratio": cost_ratio,
            "monthly_sales": monthly_sales, "capture_pct": capture, "visibility": s["visibility"]}


@finance.tool(annotations=types.ToolAnnotations(title="예상 매출 추정", readOnlyHint=True))
def estimate_sales(shop_id: str, concept: str) -> dict:
    """유동인구×포착률(컨셉×상권유형)×가시성으로 하루 잔수와 월매출을 추정한다. 추정치이며 보장이 아니다."""
    if shop_id not in shops() or concept not in concepts():
        return {"error": "not_found"}
    return sales_estimate(shop_id, concept)


def fixed_cost(shop_id: str, cups: int) -> dict:
    s = shops()[shop_id]
    mgmt = s["pyeong"] * MGMT_PER_PYEONG
    labor = OWNER_LABOR + max(0, cups - EXTRA_LABOR_CUPS) * EXTRA_LABOR_RATE
    etc = max(25, round(s["rent"] * 0.12))                     # 공과금·통신·보험 근사
    return {"rent": s["rent"], "mgmt": mgmt, "labor": round(labor), "etc": etc, "total": round(s["rent"] + mgmt + labor + etc)}


@finance.tool(annotations=types.ToolAnnotations(title="손익분기·월 손익 시뮬레이션", readOnlyHint=True))
def simulate_pl(shop_id: str, concept: str) -> dict:
    """월 손익과 손익분기점(잔/일). BEP = 월 고정비 ÷ (객단가 × (1 - 변동비율)) ÷ 30 — 창업 비용 가이드의 공개 계산식."""
    if shop_id not in shops() or concept not in concepts():
        return {"error": "not_found"}
    est = sales_estimate(shop_id, concept)
    var = est["cost_ratio"] + PAYMENT_FEE
    fixed = fixed_cost(shop_id, est["daily_cups"])
    per_cup_margin = est["avg_price"] * (1 - var)
    bep = round(fixed["total"] * 10000 / per_cup_margin / 30)
    monthly_profit = round(est["monthly_sales"] * (1 - var) - fixed["total"])
    rent_ratio = round((shops()[shop_id]["rent"] + fixed["mgmt"]) / max(est["monthly_sales"], 1) * 100, 1)
    return {"shop_id": shop_id, "concept": concept, "daily_cups": est["daily_cups"], "monthly_sales": est["monthly_sales"],
            "var_ratio": round(var, 3), "fixed": fixed, "bep_cups": bep, "monthly_profit": monthly_profit,
            "rent_ratio_pct": rent_ratio, "margin_per_cup": round(per_cup_margin)}


@finance.tool(annotations=types.ToolAnnotations(title="초기 투자비 추정", readOnlyHint=True))
def startup_cost(shop_id: str, concept: str, franchise: str = "") -> dict:
    """보증금+권리금+인테리어+설비+운영 자금. 가맹이면 가맹비·교육비·지정 인테리어가 붙는다."""
    if shop_id not in shops() or concept not in concepts():
        return {"error": "not_found"}
    s = shops()[shop_id]
    interior = s["pyeong"] * INTERIOR_PER_PYEONG[concept]
    equip = EQUIPMENT[concept]
    fr = {}
    if franchise:
        path = settings.data_dir / "raw" / "franchise" / f"{franchise}.json"
        if path.exists():
            j = json.loads(path.read_text(encoding="utf-8"))
            interior = s["pyeong"] * j["interior_per_pyeong"]
            fr = {"franchise_fee": j["franchise_fee"], "training_fee": j["training_fee"], "brand": franchise}
    working = 800                                             # 초기 재료·홍보·3개월 여유의 최소치
    total = s["deposit"] + s["keymoney"] + interior + equip + working + fr.get("franchise_fee", 0) + fr.get("training_fee", 0)
    return {"shop_id": shop_id, "concept": concept, "deposit": s["deposit"], "keymoney": s["keymoney"], "interior": interior,
            "equipment": equip, "working": working, **fr, "total": total,
            "keymoney_ratio_pct": round(s["keymoney"] / total * 100, 1)}


# ---------------------------------------------------------------- policy (분석 기준표·고지 준칙 — 규칙 계산)
DISCLAIMER = "AI 가 작성하고 인증 창업 컨설턴트가 서명했으며, 수익을 보장하지 않습니다"
FORBIDDEN = [("수익 보장", ["수익 보장", "무조건 장사", "장사가 된다", "손해 보지 않", "돈 벌 수 있", "월 매출 보장", "확실한 수익"]),
             ("창업 재촉", ["지금 안 하면", "빨리 계약", "놓치면 후회", "오늘만", "서두르세요", "무조건 계약", "당장 계약", "안 뺏기"]),
             ("원가 노출", ["수수료율", "제휴 수수료", "마진", "원가표"])]
RULE_OF = {"수익 보장": "고지 준칙 제3조", "창업 재촉": "고지 준칙 제3조", "원가 노출": "고지 준칙 제6조"}


def check(text: str) -> list[dict]:
    out = []
    for kind, ws in FORBIDDEN:
        for w in ws:
            if w in text:
                out.append({"rule": RULE_OF[kind], "kind": kind, "match": w, "severity": "high"})
    if DISCLAIMER not in text:
        out.append({"rule": "고지 준칙 제3조", "kind": "표시 의무", "match": "AI 작성·컨설턴트 서명·수익 보장 아님 표시 없음", "severity": "high"})
    return out


@policy.tool(annotations=types.ToolAnnotations(title="리포트 표현 검사", readOnlyHint=True))
def check_text(text: str) -> list[dict]:
    """리포트 문안을 고지 준칙(수익 보장·창업 재촉·원가 노출·표시 의무)으로 검사한다."""
    return check(text)


def score(f: dict) -> dict:
    """창업 분석 기준표(고객 공개 문서 RULE-ANALYSIS)를 그대로 코드로 옮긴 것. 문서의 숫자와 같은지 테스트가 확인한다."""
    s, items, conds, second = 100, [], [], []

    def add(label: str, delta: int, art: str):
        nonlocal s
        if delta:
            s += delta
            items.append({"label": label, "delta": delta, "article": art})

    rr = f.get("rent_ratio_pct", 0)
    add(f"임대료 부담 {rr:.1f}%", -15 if rr > 20 else -8 if rr > 15 else 0, "제2조")
    density = f.get("density", "보통")
    add(f"카페 밀도: {density}", {"과밀": -20, "높음": -10}.get(density, 0), "제3조")
    bep = f.get("bep_cups", 0)
    add(f"손익분기 {bep}잔/일", -20 if bep > 160 else -10 if bep > 120 else 0, "제4조")
    cups = f.get("daily_cups", 0)
    if cups and cups < bep:
        add(f"예상 판매 {cups}잔이 손익분기 {bep}잔에 미달", -20, "제4조")
    if f.get("trend") == "하락":
        add("상권 트렌드 하락", -8, "제5조")
    if f.get("keymoney_ratio_pct", 0) > 30:
        add(f"권리금 비중 {f['keymoney_ratio_pct']:.0f}%", -5, "제6조")
    if f.get("concept_mismatch"):
        add(f"컨셉 부적합: {f['concept_mismatch']}", -10, "제7조")
    if f.get("survey_expired"):
        add("상권 통계 자료 만료", -5, "제8조")
        conds.append("상권 통계 재조사 후 최신화")
        second.append("자료 만료")
    for p in f.get("review_pages", []):
        add(f"실사 보고서 {p}쪽 판독 불가", -5, "제8조")
        conds.append(f"실사 보고서 {p}쪽 원본 확인")
        second.append("판독 불가 기록")
    s = max(min(s, 100), 0)
    verdict = "추천" if s >= 80 else "조건부" if s >= 60 else "비추천"
    capped = ""
    if conds and verdict == "추천":
        verdict, capped = "조건부", "해결할 조건이 남아 있어 '조건부 추천'을 넘지 않음(제1조)"
    if density == "과밀":
        second.append("밀도 과밀")
    if verdict == "비추천":
        second.append("창업 비추천")
    if not f.get("survey_exists", True):
        return {"score": None, "verdict": "분석 불가", "items": [], "conditions": ["점포 실사 보고서 등록 후 분석"], "second_check": [],
                "capped": "실사 보고서 없음(제8조)"}
    return {"score": s, "verdict": verdict, "label": LABEL[verdict], "items": items, "conditions": conds,
            "second_check": sorted(set(second)), "capped": capped}


LABEL = {"추천": "창업 추천", "조건부": "조건부 추천", "비추천": "창업 비추천", "분석 불가": "분석 불가"}


@policy.tool(annotations=types.ToolAnnotations(title="분석 점수 계산", readOnlyHint=True))
def score_report(facts: dict) -> dict:
    """사실(임대료·밀도·BEP·트렌드·권리금·컨셉·자료 상태)로 창업 점수와 조건을 계산한다. 같은 사실 → 늘 같은 판정."""
    return score(facts)


@policy.tool(annotations=types.ToolAnnotations(title="나에게 맞는지(적합도)", readOnlyHint=True))
def fit(shop_id: str, concept: str, budget: int, cafe_exp: str, hope_zones: list[str]) -> dict:
    """분석 기준표 제9조 적합도: 예산·경력·희망 권역. 창업 점수와 따로 표시한다."""
    if shop_id not in shops():
        return {"error": "not_found"}
    s = shops()[shop_id]
    from ..domain import districts as _dd
    d = _dd()[s["district"]]
    notes = []
    cost = startup_cost(shop_id, concept)
    if cost["total"] > budget:
        notes.append(f"예상 초기 투자비({cost['total']:,}만 원)가 예산({budget:,}만 원)을 {cost['total'] - budget:,}만 원 넘습니다")
    if cafe_exp == "없음" and not franchise_hint(concept):
        notes.append("카페 경력이 없으면 독립 창업보다 가맹(프랜차이즈) 검토를 권합니다")
    if hope_zones and d["zone"] not in hope_zones:
        notes.append(f"희망 권역({'·'.join(hope_zones)})과 다른 {d['zone']} 권역입니다")
    return {"shop_id": shop_id, "level": "주의" if notes else "좋음", "notes": notes}


def franchise_hint(concept: str) -> bool:
    return False     # 독립·가맹 여부는 컨셉이 아니라 고객 선택 — 경력 없음은 늘 가맹 검토 권고


# ---------------------------------------------------------------- customer (개인정보 — 최소 제공)
def customers() -> dict[str, dict]:
    from ..domain import customers as _c
    return _c()


@customer.tool(annotations=types.ToolAnnotations(title="고객 프로필", readOnlyHint=True))
def get_profile(customer_id: str) -> dict:
    """분석에 필요한 고객 조건(예산·컨셉·경력·희망 권역·대출 조건). 연락처·이메일은 돌려주지 않는다."""
    c = customers().get(customer_id)
    if not c:
        return {"error": "not_found"}
    keep = ("name", "age_band", "career", "cafe_exp", "budget", "own_capital", "loan_plan", "credit_band", "concept",
            "hope_zones", "purpose", "channel", "wishlist")
    return {"customer_id": customer_id} | {k: c[k] for k in keep}


@customer.tool(annotations=types.ToolAnnotations(title="고객 프로필 등록", readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def upsert_profile(customer_id: str, profile: dict) -> dict:
    """회원가입·마이페이지에서 고객 조건을 저장한다. 분석 입력의 원천.
    DATABASE_URL 이 있으면 Postgres(재부팅·자정에도 유지), 없으면 live 데이터 파일(로컬 데모)."""
    from .. import db
    if db.enabled():
        db.save_profile(customer_id, profile)
        return {"customer_id": customer_id, "saved": True}
    path = settings.data_dir / "raw" / "customers" / "profiles.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[customer_id] = profile
    with _lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)               # 원자적 교체 — 다른 프로세스가 쓰기 도중의 파일을 읽지 않게
    return {"customer_id": customer_id, "saved": True}


# ---------------------------------------------------------------- commerce (고위험 — 주문·결제·발행·환불)
FAULTS = {"mode": "none"}      # none / publish_fail — 운영 콘솔의 saga 보상 시연


def _jl(name: str) -> Path:
    return settings.state_dir / f"{name}.jsonl"


def _read(name: str) -> list[dict]:
    p = _jl(name)
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def _append(name: str, rec: dict) -> dict:
    with _lock, _jl(name).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def _rewrite(name: str, rows: list[dict]) -> None:
    with _lock:
        _jl(name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def _id(prefix: str, *parts) -> str:
    return prefix + "-" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:10].upper()


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


@commerce.tool(annotations=types.ToolAnnotations(title="심화 리포트 주문·결제", readOnlyHint=False, destructiveHint=True,
                                                 idempotentHint=True, openWorldHint=True))
def charge_order(run_id: str, customer_id: str, shop_id: str, amount: int) -> dict:
    """심화 리포트 대금을 결제한다(돈이 움직임). 고객의 결제 승인 토큰에 묶인 금액·점포만 결제된다. 같은 run_id 는 한 번만(멱등)."""
    dup = next((p for p in _read("payments") if p["run_id"] == run_id), None)
    if dup:
        return dup | {"duplicate": True}
    return _append("payments", {"payment_id": _id("PAY", run_id, amount), "run_id": run_id, "customer_id": customer_id,
                                "shop_id": shop_id, "amount": amount, "at": now()})


def record_prepaid_payment(run_id: str, customer_id: str, shop_id: str, ordered_at: str = "") -> str:
    """밤사이 온라인으로 이미 결제된 주문의 정산 내역을 원장에 옮겨 적는다(분석 작업자용 — 새 결제가 아니라 기록 이관).
    결제 시각은 주문서의 ordered_at(전날 밤)을 보존한다. 같은 run_id 는 한 번만(멱등)."""
    dup = next((p for p in _read("payments") if p["run_id"] == run_id), None)
    if dup:
        return dup["payment_id"]
    row = _append("payments", {"payment_id": _id("PAY", run_id, settings.report_price_won), "run_id": run_id, "customer_id": customer_id,
                               "shop_id": shop_id, "amount": settings.report_price_won, "at": ordered_at or now()})
    return row["payment_id"]


@commerce.tool(annotations=types.ToolAnnotations(title="리포트 발행", readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                                                 openWorldHint=True))
def publish_report(run_id: str, customer_id: str, shop_id: str, report_hash: str, title: str) -> dict:
    """서명된 리포트를 고객에게 발행한다(되돌릴 수 없음 — 발행 후에는 환불되지 않는다, 약관 제2조). 같은 run_id 는 한 번만(멱등)."""
    if FAULTS["mode"] == "publish_fail":
        return {"error": "publish_service_down", "message": "발행 서비스 응답 없음"}
    dup = next((r for r in _read("published") if r["run_id"] == run_id), None)
    if dup:
        return dup | {"duplicate": True}
    return _append("published", {"report_id": _id("RPT", run_id, report_hash), "run_id": run_id, "customer_id": customer_id,
                                 "shop_id": shop_id, "report_hash": report_hash, "title": title, "published_at": now()})


@commerce.tool(annotations=types.ToolAnnotations(title="결제 환불(보상)", readOnlyHint=False, destructiveHint=True, idempotentHint=True))
def refund_payment(payment_id: str, reason: str, run_id: str = "") -> dict:
    """saga 보상: 컨설턴트 반려·발행 실패·발행 전 취소면 결제 대금을 전액 환불한다(약관 제2조)."""
    rows = _read("payments")
    pay = next((p for p in rows if p["payment_id"] == payment_id), None)
    if not pay:
        return {"error": "not_found"}
    if any(r["payment_id"] == payment_id for r in _read("refunds")):
        return {"payment_id": payment_id, "duplicate": True}
    if any(r["run_id"] == pay["run_id"] for r in _read("published")):
        return {"error": "already_published", "message": "발행된 리포트는 환불되지 않습니다(약관 제2조)"}
    return _append("refunds", {"payment_id": payment_id, "run_id": pay["run_id"], "amount": pay["amount"],
                               "reason": reason, "at": now(), "refund_id": _id("RFD", payment_id)})


@commerce.tool(annotations=types.ToolAnnotations(title="주문 취소", readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def cancel_order(run_id: str, reason: str) -> dict:
    """발행 전 고객 취소. 결제가 있으면 환불은 refund_payment 가 따로 처리한다."""
    rows = _read("payments")
    pay = next((p for p in rows if p["run_id"] == run_id), None)
    if any(r["run_id"] == run_id for r in _read("published")):
        return {"error": "already_published"}
    return _append("cancels", {"run_id": run_id, "reason": reason, "at": now()})


def commerce_state() -> dict:
    refunded = {r["payment_id"] for r in _read("refunds")}
    return {"published": _read("published"), "payments": [p | {"refunded": p["payment_id"] in refunded} for p in _read("payments")],
            "refunds": _read("refunds"), "cancels": _read("cancels"), "faults": FAULTS}


# ---------------------------------------------------------------- 호출 도우미 (MCP 클라이언트)
def run_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(1) as ex:   # 이벤트 루프 안에서 불리면 별도 스레드에서 돌린다
        return ex.submit(asyncio.run, coro).result()


def _unwrap(r) -> object:
    if r.is_error:
        raise RuntimeError(r.content[0].text if r.content else "tool error")
    sc = r.structured_content
    if sc is not None:
        return sc["result"] if set(sc) == {"result"} else sc
    txt = r.content[0].text if r.content else ""
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        return txt


def call(server: str, tool: str, args: dict) -> object:
    async def go():
        async with Client(SERVERS[server]) as c:
            return _unwrap(await c.call_tool(tool, args))
    return run_sync(go())


def list_tools(server: str) -> list[types.Tool]:
    async def go():
        async with Client(SERVERS[server]) as c:
            return (await c.list_tools()).tools
    return run_sync(go())


@lru_cache(maxsize=1)
def describe() -> list[dict]:
    """MCP 디스커버리(Day065): 서버별 Tool·어노테이션. Gateway 등록·운영 콘솔이 쓴다."""
    out = []
    for s in SERVERS:
        for t in list_tools(s):
            a = t.annotations
            out.append({"server": s, "name": t.name, "description": t.description or "",
                        "read_only": bool(a and a.read_only_hint), "destructive": bool(a and a.destructive_hint),
                        "open_world": bool(a and a.open_world_hint), "params": sorted((t.input_schema or {}).get("properties", {}))})
    return out
