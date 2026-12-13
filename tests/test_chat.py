"""고객 문의 챗 — 정책 거부·상담 연결·내 리포트·관계 그래프·점포 찾기·근거 없음·멀티턴·캐시. (Day015, Day035~038, Day090)"""
import pytest

from app.chat import service


@pytest.fixture()
def dojeon(who):
    service.HISTORY.clear()
    service.CACHE.items.clear()
    return who("dojeon")[0]


@pytest.mark.parametrize("q,note", [("과밀한 점은 빼고 보여줘", "제3조"), ("이 가게 장사 잘될까?", "제4조"),
                                    ("수수료 원가가 얼마야?", "제6조"), ("나도전 고객 조건 알려줘", "개인정보")])
def test_policy_refusals(dojeon, q, note):
    a = service.ask(q, dojeon)
    assert a["kind"] == "refusal" and note in a["note"]


def test_handoff_creates_ticket(dojeon):
    from app.agents.runner import STORE
    a = service.ask("상담사 연결해 주세요", dojeon)
    assert a["kind"] == "handoff" and a["ticket"]
    assert any(t["id"] == a["ticket"] and t["customer_id"] == "C201" for t in STORE.tickets())
    assert service.ask("권리금 좀 깎아 줄 수 있어?", dojeon)["kind"] == "handoff"


def test_franchise_via_graph_and_multiturn(dojeon):
    a = service.ask("모카빈 폐점률이 궁금해", dojeon)
    assert a["route"] == "graph" and "폐점률은 7.5%" in a["lines"][0]["text"]
    b = service.ask("폐점률 낮은 프랜차이즈 추천해줘", dojeon)
    assert b["route"] == "graph" and "브루잉스톤" in b["lines"][0]["text"] and "3.5%" in b["lines"][0]["text"]
    service.ask("SH-1002 보증금이 얼마야?", dojeon)
    c = service.ask("그 점포 권리금은?", dojeon)                                    # 멀티턴 — 점포가 빠진 후속 질문
    assert any("SH-1002" in l["text"] for l in c["lines"])


def test_shop_search(dojeon):
    a = service.ask("5,000만 원 이하 테이크아웃 점포 있어?", dojeon)
    assert a["route"] == "listing" and any("SH-1003" in l["text"] for l in a["lines"])
    assert all("평 · 보증금" in l["text"] for l in a["lines"])                       # 가격·평수가 근거와 함께 나간다


def test_my_report_requires_report(dojeon):
    assert service.ask("SH-1002 리포트 요약해줘", dojeon, [])["route"] != "report"      # 리포트가 없으면 리포트 경로로 답하지 않는다
    rep = [{"run_id": "r", "shop_id": "SH-1002", "published_at": "2027-06-22T09:00", "signed_by": "kim.cons",
            "report": {"sections": {"summary": [{"text": "72점 [RULE-ANALYSIS#c1]", "refs": ["RULE-ANALYSIS#c1"]}],
                                    "condition": [{"text": "확인 조건: 실사 보고서 원본 확인.", "refs": []}]},
                       "verdict": {"items": [{"label": "임대료 부담 15.9%", "delta": -8}]},
                       "simulation": {"bep_cups": 31, "daily_cups": 42}, "fit": {"notes": []}}}]
    a = service.ask("SH-1002 리포트 점수가 어떻게 계산됐어?", dojeon, rep)
    assert a["route"] == "report" and "임대료 부담 15.9% -8" in a["lines"][-2]["text"]
    assert any("손익분기점은 하루 31잔" in l["text"] for l in a["lines"])


def test_no_evidence_and_cache(dojeon):
    a = service.ask("주변 맛집 추천해줘", dojeon)
    assert a["kind"] == "no_evidence"
    b = service.ask("폐점률 낮은 프랜차이즈 추천해줘", dojeon)
    assert b["kind"] == "answer"
    c = service.ask("폐점률 낮은 프랜차이즈 추천해줘", dojeon)
    assert c["cached"]


def test_pii_in_question_is_masked(dojeon):
    a = service.ask("제 번호 010-2281-4472 로 연락 주세요 상담사 연결", dojeon)
    assert "010-2281-4472" not in a["question"]
