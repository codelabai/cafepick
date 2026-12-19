"""Knowledge Lake·관계 그래프·데이터 생성기. (Day024~038, Day095~098)"""
import importlib.util
import json
import re
from pathlib import Path
from zipfile import ZipFile

from app.config import PINNED, ROOT
from app.lake.runtime import lake
from app.mcp import servers


def test_seven_formats_and_layers():
    s = lake().report.summary()
    assert s["raw_files"] == 26 and s["clean_docs"] == 26 and not s["failed"]
    assert set(s["by_format"]) == {"scan", "xlsx", "md", "html", "jsonl", "hwpx", "csv"}
    assert s["by_class"] == {"public": 17, "internal": 6, "restricted": 3}


def _assert_raw_matches(expected, generated):
    """압축 방식이 달라도 파일 목록과 문서 내부 내용은 같아야 한다."""
    def files(root):
        return {p.relative_to(root) for p in root.rglob("*") if p.is_file()}

    paths = files(expected)
    assert paths == files(generated)
    for path in sorted(paths):
        left, right = expected / path, generated / path
        if path.suffix.lower() not in {".docx", ".xlsx", ".pptx", ".hwpx"}:
            assert left.read_bytes() == right.read_bytes(), path
            continue
        with ZipFile(left) as a, ZipFile(right) as b:
            assert a.namelist() == b.namelist(), path
            for x, y in zip(a.infolist(), b.infolist(), strict=True):
                assert a.read(x) == b.read(y), (path, x.filename)


def test_committed_raw_matches_generator(tmp_path):
    """기준일로 재생성한 원본 데이터와 저장소의 내용을 대조한다."""
    spec = importlib.util.spec_from_file_location("make_data", ROOT / "data" / "make_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path
    mod.generate(PINNED, out)
    _assert_raw_matches(ROOT / "data" / "raw", out / "raw")
    assert (ROOT / "data" / "manifest.json").read_bytes() == (out / "manifest.json").read_bytes()


def test_ocr_fallback_and_review_page():
    scans = lake().scans
    assert any(p["method"] == "ocr_accurate" for s in scans.values() for p in s["pages"])        # 1차 미달 → 2차 OCR 로 복원
    assert lake().report.review == [{"doc_id": "SUR-SH1001", "page": 3, "title": "동선 평가", "confidence": 0.74}]
    assert not any("□" in c.text for c in lake().chunks)                                        # 훼손 글자는 색인에 없다
    sur = servers.call("inventory", "get_survey", {"shop_id": "SH-1001"})
    assert sur["review_pages"] == [3] and not sur["pages"][2]["readable"] and sur["pages"][2]["text"] == ""


def test_district_stats_expiry_is_relative_to_today():
    dg106 = servers.call("district", "get_district", {"district_id": "DG-106"})     # 회기 대학가 — 조사일 95일 전
    assert dg106["expired"] and dg106["survey_age_days"] == 95
    assert not servers.call("district", "get_district", {"district_id": "DG-103"})["expired"]


def test_masking_before_index():
    text = " ".join(c.text for c in lake().chunks)
    for raw in ("010-2281-4472", "sohee.yoon@example.com", "930518-1234567", "110-42-387291"):
        assert raw not in text
    assert lake().report.masked == {"휴대전화": 1, "이메일": 1, "주민등록번호": 1, "계좌번호": 1}


def test_class_filter_hides_restricted_before_search():
    for q in ("다온은행 창업자금 대출 수수료", "나도전 고객 상담", "컨설턴트 역량 점검"):
        for h in lake().search(q, "internal", k=8):
            assert h["class"] != "restricted"
    assert any(h["doc_id"] == "CONF-FEE" for h in lake().search("다온은행 창업자금 대출 수수료", "restricted", k=6))


def test_graph_brand_queries_and_rejected_items():
    from app.graph.cypher import TEMPLATES, run
    r = run(lake().graph, TEMPLATES["low_close_brands"], {}, "public")
    assert [(x["b.name"], x["f.close_rate"]) for x in r.rows] == [("브루잉스톤", 3.5), ("모카빈", 7.5)]
    r2 = run(lake().graph, TEMPLATES["district_brands"], {"did": "DG-103"}, "public")
    assert {(x["b.name"], x["r.stores_in"]) for x in r2.rows} == {("모카빈", 3), ("카페온길", 2)}   # 입점 수는 관계 속성
    r3 = run(lake().graph, TEMPLATES["brand_franchisor"], {"brand": "모카빈"}, "public")
    assert r3.rows[0]["f.name"] == "모카빈코리아(주)" and r3.rows[0]["f.close_rate"] == 7.5 and r3.rows[0]["f.stores"] == 412
    rejected = {x["item"].get("type") or x["item"].get("label") for x in lake().graph.rejected}
    assert rejected == {"INTERESTED_IN", "Team"}             # 스키마 밖 관계(고객→점포)·라벨(팀)은 검증 층이 버린다


def test_analysis_rule_document_matches_code():
    """고객 공개 분석 기준표의 숫자 = 코드의 숫자. 문서만 바꾸고 코드를 안 바꾸면 이 테스트가 깨진다."""
    doc = (ROOT / "data" / "raw" / "rules" / "analysis_rule.md").read_text(encoding="utf-8")
    for phrase in ("80점 이상은 '창업 추천'", "60점 미만은 '창업 비추천'", "15%를 넘으면 8점, 20%를 넘으면 15점",
                   "'과밀'이면 20점, '높음'이면 10점", "120잔을 넘으면 10점, 160잔을 넘으면 20점", "못 미치면 20점",
                   "'하락'이면 8점", "30%를 넘으면 5점", "맞지 않으면 10점", "90일을 넘었으면 5점",
                   "판독할 수 없는 페이지가 있으면 5점", "실사 보고서가 없으면 분석하지 않는다"):
        assert phrase in doc, phrase
    base = {"rent_ratio_pct": 0, "density": "보통", "bep_cups": 100, "daily_cups": 150, "trend": "유지",
            "keymoney_ratio_pct": 10, "survey_exists": True, "review_pages": []}
    assert servers.score(base)["score"] == 100 and servers.score(base)["verdict"] == "추천"
    assert servers.score(base | {"rent_ratio_pct": 21.0})["score"] == 85                        # 제2조 — 20% 초과는 15점
    dense = servers.score(base | {"density": "과밀"})                                          # 제3조
    assert dense["score"] == 80 and "밀도 과밀" in dense["second_check"]                        # 과밀은 2차 확인 대상
    deficit = servers.score(base | {"bep_cups": 170, "daily_cups": 90})                        # 제4조 — BEP 초과 + 판매 미달
    assert deficit["score"] == 60 and deficit["verdict"] == "조건부"
    review = servers.score(base | {"review_pages": [3]})                                       # 제8조 — 판독 불가 페이지
    assert review["score"] == 95 and review["verdict"] == "조건부" and review["capped"]         # 조건이 남으면 '추천' 불가
    assert "판독 불가 기록" in review["second_check"]
    nope = servers.score(base | {"survey_exists": False})                                      # 제8조 — 실사 없으면 분석 불가
    assert nope["score"] is None and nope["verdict"] == "분석 불가"
    bad = servers.score(base | {"density": "과밀", "trend": "하락", "rent_ratio_pct": 21.0, "bep_cups": 170})
    assert bad["verdict"] == "비추천" and "창업 비추천" in bad["second_check"]                   # 비추천도 2차 확인 대상


def test_finance_simulation_matches_public_formula():
    """손익 시뮬레이션은 창업 비용 가이드의 공개 계산식 그대로다 — SH-1001 브런치 카페 고정값."""
    sim = servers.call("finance", "simulate_pl", {"shop_id": "SH-1001", "concept": "브런치 카페"})
    assert (sim["daily_cups"], sim["monthly_sales"], sim["bep_cups"]) == (47, 1340, 29)
    assert sim["rent_ratio_pct"] == 17.2 and sim["monthly_profit"] == 311
    cost = servers.call("finance", "startup_cost", {"shop_id": "SH-1001", "concept": "브런치 카페"})
    assert cost["total"] == 15100 and cost["keymoney_ratio_pct"] == 16.6
    fr = servers.call("finance", "startup_cost", {"shop_id": "SH-1001", "concept": "브런치 카페", "franchise": "모카빈"})
    assert fr["franchise_fee"] == 1500 and fr["training_fee"] == 300 and fr["interior"] == 3780   # 가맹은 지정 인테리어 단가


def test_manifest_dates_are_anchor_relative():
    m = json.loads((ROOT / "data" / "manifest.json").read_text(encoding="utf-8"))
    assert m["generated_at"] == PINNED.isoformat()
    sur = next(d for d in m["documents"] if d["doc_id"] == "SUR-SH1001")
    assert sur["date"] == "2027-06-09"
    req = json.loads((ROOT / "data" / "raw" / "customers" / "requests.json").read_text(encoding="utf-8"))
    assert re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", req[0]["ordered_at"])
