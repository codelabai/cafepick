"""고객 문의 챗 — 정책 거부·상담 연결·내 분석서·관계 그래프·점포 찾기·근거 없음·멀티턴·캐시. (Day015, Day035~038, Day090)"""
import pytest

from app.chat import service


@pytest.fixture()
def dojeon(who):
    service.HISTORY.clear()
    service.CACHE.items.clear()
    return who("dojeon")[0]


@pytest.mark.parametrize("q,note", [("사고 이력은 빼고 보여줘", "제3조"), ("이 차 나중에 팔 때 시세 유지될까?", "제5조"),
                                    ("SH-1001 매입가 얼마야?", "제8조"), ("윤소희 고객 분석 조건 알려줘", "개인정보")])
def test_policy_refusals(dojeon, q, note):
    a = service.ask(q, dojeon)
    assert a["kind"] == "refusal" and note in a["note"]


def test_handoff_creates_ticket(dojeon):
    from app.agents.runner import STORE
    a = service.ask("상담원 연결해 주세요", dojeon)
    assert a["kind"] == "handoff" and a["ticket"]
    assert any(t["id"] == a["ticket"] and t["customer_id"] == "C101" for t in STORE.tickets())
    assert service.ask("가격 좀 깎아 줄 수 있어?", dojeon)["kind"] == "handoff"


def test_recall_via_graph_and_multiturn(dojeon):
    a = service.ask("SH-1001 폐점 대상이야?", dojeon)
    assert a["route"] == "graph" and "FRC-모카빈" in a["lines"][0]["text"] and "미조치" in a["lines"][0]["text"]
    b = service.ask("그 차 보증 기간은?", dojeon)
    assert b["route"] == "search" and any("SH-1001" in l["text"] for l in b["lines"])


def test_listing_search(dojeon):
    a = service.ask("1,100만 원 이하 경차 있어?", dojeon)
    assert a["route"] == "listing" and all("새솔 라온" in l["text"] for l in a["lines"])
    assert {"SH-1001", "CP-1005"} <= {l["refs"][0][4:] for l in a["lines"]}


def test_my_report_requires_report(dojeon):
    assert service.ask("SH-1001 분석 요약해줘", dojeon, [])["route"] != "report"          # 분석서가 없으면 분석서 경로로 답하지 않는다
    rep = [{"run_id": "r", "vid": "SH-1001", "published_at": "2027-06-22T09:00", "signed_by": "hong.cons",
            "report": {"sections": {"summary": [{"text": "88점 [RULE-VERDICT#c1]", "refs": ["RULE-VERDICT#c1"]}],
                                    "condition": [{"text": "계약 조건: 폐점 조치.", "refs": []}]},
                       "verdict": {"items": [{"label": "폐점 미조치", "delta": -10}]}, "fit": {"notes": []}}}]
    a = service.ask("SH-1001 분석 조건이 뭐야?", dojeon, rep)
    assert a["route"] == "report" and "폐점 미조치 -10" in a["lines"][-1]["text"]


def test_no_evidence_and_cache(dojeon):
    a = service.ask("근처 맛집 추천해줘", dojeon)
    assert a["kind"] == "no_evidence"
    b = service.ask("단순 변심 환불 조건은?", dojeon)
    assert b["kind"] == "answer" and "3일" in b["lines"][0]["text"]
    c = service.ask("단순 변심 환불 조건은?", dojeon)
    assert c["cached"]


def test_pii_in_question_is_masked(dojeon):
    a = service.ask("제 번호 010-4821-7730 으로 연락 주세요 상담원 연결", dojeon)
    assert "010-4821-7730" not in a["question"]
