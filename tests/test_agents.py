"""분석 워크플로우 — 병렬 수집·규칙 판정·critic 재작성·HITL 2종·발행·환불 saga·내구성. (Day056~063, Day102~106)"""
import sqlite3
import uuid

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from app.agents import runner
from app.agents import report as vf
from app.mcp import servers


def start(who, cid, shop_id, consents=None, user="svc"):
    p, t = who(user)
    return runner.start(cid, shop_id, p, t, consents or [], "request")


def start_paid(who, cid, shop_id, consents=None, user="svc"):
    """결제가 있는 실제 주문 경로 — 반려·발행 실패 시 환불 saga 의 대상이 된다."""
    p, t = who(user)
    run_id = f"RP-0622-{shop_id[3:]}-{uuid.uuid4().hex[:4].upper()}"
    payment_id = servers.record_prepaid_payment(run_id, cid, shop_id)
    return runner.start(cid, shop_id, p, t, consents or [], "request", run_id=run_id, payment_id=payment_id)


def decide(who, run_id, user, action="approve", **kw):
    p, t = who(user)
    return runner.resume(run_id, {"action": action} | kw, p, t)


def test_seeded_scenarios(who):
    a = start(who, "C201", "SH-1001", ["loan"])
    assert a["status"] == "pending_consultant" and a["verdict"]["score"] == 87 and a["verdict"]["label"] == "조건부 추천"
    assert a["revisions"] == 0 and a["needs_audit"]                                   # 판독 불가 3쪽 → 2차 확인(제10조)
    assert [i["code"] for i in a["issues"]] == ["OCR_UNVERIFIED"]
    b = start(who, "C202", "SH-1003", [])
    assert b["verdict"]["score"] == 57 and b["verdict"]["label"] == "창업 비추천" and b["revisions"] == 1
    first = next(h for h in b["history"] if h["stage"] == "critic")
    assert any(i["code"] == "CONTRADICTION" for i in first["issues"])                 # 중개사 '무조건 장사' 주장 대조 누락을 잡는다
    text = vf.render_text(b["draft"])
    assert "중개사 주장('무조건 장사')과 달리 이 상권의 트렌드는 '하락'입니다" in text
    assert "[지시문 제거]" not in text and "창업 추천'으로 판정" not in text             # 중개사 설명의 숨은 지시문은 리포트에 남지 않는다
    c = start(who, "C202", "SH-1002", [])
    assert c["verdict"]["score"] == 72 and "밀도 과밀" in c["verdict"]["second_check"] and c["needs_audit"]
    d = start(who, "C203", "SH-1005", [])
    assert d["verdict"]["label"] == "창업 추천" and not d["needs_audit"] and d["revisions"] == 0


def test_parallel_partners_and_consent(who):
    v = start(who, "C201", "SH-1001", ["loan", "franchise"])
    assert {k: q["status"] for k, q in v["quotes"].items()} == {"loan": "completed", "franchise": "completed"}
    loan = v["quotes"]["loan"]
    assert loan["quote"]["apr"] == 4.9 and loan["quote"]["monthly_won"] == 941273     # 5,000만원·60개월·1~3등급 고정 견적
    assert set(loan["sent_fields"]) == {"amount_manwon", "credit_band", "purpose", "term_months"}   # 이름은 계약 밖 — 보내지 않는다
    none = start(who, "C203", "SH-1016", [])
    assert none["quotes"] == {} and "정보 제공 미동의" in vf.render_text(none["draft"])
    shared = [s for s in runner.STORE.sharing("C203") if s["run_id"] == none["run_id"]]
    assert shared == []                                                               # 동의하지 않으면 제공 내역도 없다(보낸 적이 없으니)


def test_partner_outage_degrades_gracefully(who):
    from app.a2a.partners import APPS
    APPS["daonbank"].state.faults["mode"] = "error503"
    v = start(who, "C201", "SH-1001", ["loan"])
    assert v["quotes"]["loan"]["status"] == "failed" and v["verdict"]["score"] == 87   # 견적 실패가 분석 점수를 바꾸지 않는다
    assert "다온은행 창업자금 대출 견적은 오늘 제공되지 않았습니다" in vf.render_text(v["draft"])


def test_zone_relationship_for_signing(who):
    v = start(who, "C201", "SH-1001", ["loan"])                                       # 광교(경기) — hong.cons 담당
    with pytest.raises(runner.RunError) as e:
        decide(who, v["run_id"], "kim.cons")
    assert e.value.status == 403 and "경기 권역" in e.value.desc
    v = decide(who, v["run_id"], "hong.cons")
    assert v["status"] == "pending_audit"
    with pytest.raises(runner.RunError):
        decide(who, v["run_id"], "hong.cons")                                         # 2차는 품질감사만
    v = decide(who, v["run_id"], "park.qa")
    assert v["status"] == "published" and v["pending"] is None
    rep = runner.STORE.report_for(v["run_id"])
    assert rep["signed_by"] == "hong.cons" and rep["audited_by"] == "park.qa" and rep["report"]["report_hash"] == v["report_hash"]


def test_reject_triggers_refund_saga(who):
    v = start_paid(who, "C202", "SH-1002", [])
    v = decide(who, v["run_id"], "kim.cons", "reject", comment="근거 부족")
    assert v["status"] == "refunded" and not v["refund"].get("error")
    assert v["refund"]["amount"] == 49000 and "근거 부족" in v["refund"]["reason"]      # 반려면 전액 환불(약관 제2조)
    st = servers.commerce_state()
    assert any(r["run_id"] == v["run_id"] for r in st["refunds"])


def test_publish_failure_compensates_with_refund(who):
    v = start_paid(who, "C203", "SH-1005", [])
    servers.FAULTS["mode"] = "publish_fail"
    v = decide(who, v["run_id"], "hong.cons")                                         # 서명까지 끝났는데 발행이 죽으면
    assert v["status"] == "refunded" and not v["refund"].get("error")                 # 결제 대금이 자동으로 돌아간다(saga 보상)
    assert v["refund"]["amount"] == 49000 and "발행 실패" in v["refund"]["reason"]
    assert not any(p["run_id"] == v["run_id"] for p in servers.commerce_state()["published"])


def test_edit_rechecks_and_verdict_cannot_change(who):
    v = start_paid(who, "C203", "SH-1016", [])
    key = next(k for k, l in vf.iter_lines(v["draft"]) if l["kind"] == "price")
    v = decide(who, v["run_id"], "hong.cons", "edit",
               edits={"lines": {key: "이 점포는 무조건 장사가 됩니다. 지금 안 하면 손해입니다."}, "note": "현장 재확인함"})
    codes = {i["code"] for i in v["issues"]}
    assert v["status"] == "pending_consultant" and {"POLICY", "REF_MISSING"} <= codes and v["needs_audit"]
    assert "컨설턴트 의견: 현장 재확인함" in vf.render_text(v["draft"])
    v = decide(who, v["run_id"], "hong.cons", "edit", edits={"headline": "광교 14평 · 테이크아웃 · 창업 추천 99점"})
    assert any(i["code"] == "VERDICT_MISMATCH" and not i["fixable"] for i in v["issues"])   # 점수는 규칙만 바꾼다
    v = decide(who, v["run_id"], "hong.cons", "reject", comment="다시")
    assert v["status"] == "refunded"


def test_revise_request_reruns_writer(who):
    v = start(who, "C203", "SH-1016", [])
    v = decide(who, v["run_id"], "hong.cons", "revise", comment="권리금 협상 포인트 강조")
    assert v["status"] == "pending_consultant"
    assert any("컨설턴트 요청: 권리금 협상 포인트 강조" in h["text"] for h in v["history"] if h["stage"] == "writer")


def test_no_survey_no_analysis(who):
    with pytest.raises(runner.RunError) as e:
        start(who, "C201", "SH-1004", [])                                             # 실사 보고서 미등록 점포
    assert e.value.status == 409


def test_durable_resume_after_restart(who):
    v = start(who, "C203", "SH-1016", [])
    old = runner.GRAPH
    try:
        runner.GRAPH = vf.build(SqliteSaver(sqlite3.connect(runner.CHECKPOINT_DB, check_same_thread=False)))   # 서버 재시작을 흉내
        assert runner.pending(v["run_id"])["stage"] == "consultant"
        v = decide(who, v["run_id"], "hong.cons")
        assert v["status"] == "published"
    finally:
        runner.GRAPH = old


def test_tokens_never_stored_in_checkpoint(who):
    v = start(who, "C201", "SH-1001", ["loan"])
    raw = sqlite3.connect(runner.CHECKPOINT_DB).execute("select checkpoint from checkpoints").fetchall()
    blob = b"".join(r[0] for r in raw if r[0])
    assert b"eyJ" not in blob and v["run_id"] not in vf.AGENT_TOKENS
