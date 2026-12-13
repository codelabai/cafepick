"""분석 워크플로우 — 병렬 진단·규칙 분석·critic 재작성·HITL 3종·발행·결제 saga·내구성. (Day056~063, Day102~106)"""
import sqlite3

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from app.agents import runner
from app.agents import verdict as vf
from app.mcp import servers


def start(who, cid, vid, consents=None, user="svc"):
    p, t = who(user)
    return runner.start(cid, vid, p, t, consents or [], "request")


def decide(who, run_id, user, action="approve", **kw):
    p, t = who(user)
    return runner.resume(run_id, {"action": action} | kw, p, t)


def test_seeded_scenarios(who):
    a = start(who, "C101", "SH-1001", ["loan"])
    assert a["status"] == "pending_consultant" and a["verdict"]["score"] == 88 and a["verdict"]["label"] == "조건부 추천"
    assert a["revisions"] == 1 and a["needs_audit"]                                   # 직거래 시세 인용 → 재작성, 판독 불가 → 2차
    assert [i["code"] for i in a["issues"]] == ["OCR_UNVERIFIED"]
    b = start(who, "C102", "SH-1003", ["loan", "insurance"])
    assert b["verdict"]["score"] == 79 and b["revisions"] == 1 and not b["needs_audit"]
    first = next(h for h in b["history"] if h["stage"] == "critic")
    assert any(i["code"] == "CONTRADICTION" for i in first["issues"])                  # 판매자 '무폐점' 주장 대조 누락을 잡는다
    text = vf.render_text(b["draft"])
    assert "판매자 주장(무폐점)과 달리 실사 보고서 분석은 '단순 교환'" in text and "[지시문 제거]" not in text and "구매 추천'으로" not in text
    c = start(who, "C103", "SH-1002", ["insurance"])
    assert c["verdict"]["label"] == "구매 비추천" and set(c["verdict"]["second_check"]) == {"구매 비추천", "사고(골격 수리)"}


def test_parallel_partners_and_consent(who):
    v = start(who, "C102", "CP-1010", ["loan", "insurance"])
    assert {k: q["status"] for k, q in v["quotes"].items()} == {"loan": "completed", "insurance": "completed"}
    none = start(who, "C102", "CP-1019", [])
    assert none["quotes"] == {} and "정보 제공 미동의" in vf.render_text(none["draft"])
    shared = [s for s in runner.STORE.sharing("C102") if s["run_id"] == none["run_id"]]
    assert shared == []                                                                # 동의하지 않으면 제공 내역도 없다(보낸 적이 없으니)


def test_partner_outage_degrades_gracefully(who):
    from app.a2a.partners import APPS
    APPS["mocafe"].state.faults["mode"] = "error503"
    v = start(who, "C103", "SH-1005", ["insurance"])
    assert v["quotes"]["insurance"]["status"] == "failed" and v["verdict"]["score"] == 100
    assert "모카빈 보험료 견적은 오늘 제공되지 않았습니다" in vf.render_text(v["draft"])


def test_branch_relationship_for_signing(who):
    v = start(who, "C101", "SH-1001", ["loan"])
    with pytest.raises(runner.RunError) as e:
        decide(who, v["run_id"], "hong.appr")
    assert e.value.status == 403 and "수원 지점" in e.value.desc
    v = decide(who, v["run_id"], "hong.cons")
    assert v["status"] == "pending_audit"
    with pytest.raises(runner.RunError):
        decide(who, v["run_id"], "hong.cons")                                         # 2차는 품질감사만
    v = decide(who, v["run_id"], "park.qa")
    assert v["status"] == "published" and v["pending"]["stage"] == "customer"
    rep = runner.STORE.report_for(v["run_id"])
    assert rep["signed_by"] == "hong.cons" and rep["audited_by"] == "park.qa" and rep["report"]["report_hash"] == v["report_hash"]


def test_reserve_saga_success_and_customer_only(who):
    v = start(who, "C102", "SH-1003", ["loan"])
    v = decide(who, v["run_id"], "hong.cons")
    with pytest.raises(runner.RunError) as e:
        decide(who, v["run_id"], "dojeon", "reserve")
    assert e.value.status == 403
    v = decide(who, v["run_id"], "sohee", "reserve")
    assert v["status"] == "reserved" and [s["step"] for s in v["deal"]["steps"]] == ["hold_vehicle", "charge_deposit", "issue_contract"]
    assert v["deal"]["amount"] == 100000


def test_saga_compensates_on_contract_failure(who):
    v = start(who, "C103", "SH-1005", [])
    v = decide(who, v["run_id"], "hong.appr")
    servers.FAULTS["mode"] = "contract_fail"
    v = decide(who, v["run_id"], "gogyeol", "reserve")
    assert v["status"] == "reserve_failed" and v["deal"]["compensated"]
    assert [s["step"] for s in v["deal"]["steps"]] == ["hold_vehicle", "charge_deposit", "issue_contract", "refund_deposit", "release_hold"]
    st = servers.commerce_state()
    pay = next(p for p in st["payments"] if p["run_id"] == v["run_id"])
    assert pay["refunded"] and all(h.get("released") for h in st["holds"] if h["run_id"] == v["run_id"])


def test_price_change_after_report_blocks_deal(who):
    v = start(who, "C102", "CP-1010", [])
    v = decide(who, v["run_id"], "hong.appr")
    servers.PRICE_OVERRIDE["CP-1010"] = 2790
    v = decide(who, v["run_id"], "sohee", "reserve")
    assert v["status"] == "reserve_failed" and "분석을 다시 받아야" in v["deal"]["error"] and not v["deal"]["compensated"]
    assert not any(p["run_id"] == v["run_id"] for p in servers.commerce_state()["payments"])   # 결제 전에 멈춘다


def test_edit_rechecks_and_verdict_cannot_change(who):
    v = start(who, "C102", "CP-1019", [])
    key = next(k for k, l in vf.iter_lines(v["draft"]) if l["kind"] == "price")
    v = decide(who, v["run_id"], "hong.appr", "edit", edits={"lines": {key: "가격이 오를 점포입니다. 지금 안 사면 손해입니다."}, "note": "실차 확인함"})
    codes = {i["code"] for i in v["issues"]}
    assert v["status"] == "pending_consultant" and {"POLICY", "REF_MISSING"} <= codes and v["needs_audit"]
    assert "컨설턴트 의견: 실차 확인함" in vf.render_text(v["draft"])
    v = decide(who, v["run_id"], "hong.appr", "edit", edits={"headline": "한결 미르 2023년식 · 구매 추천 95점"})
    assert any(i["code"] == "VERDICT_MISMATCH" and not i["fixable"] for i in v["issues"])
    v = decide(who, v["run_id"], "hong.appr", "reject", comment="다시")
    assert v["status"] == "rejected"


def test_revise_request_reruns_writer(who):
    v = start(who, "C103", "CP-1017", [])
    v = decide(who, v["run_id"], "hong.appr", "revise", comment="배터리 SOH 강조")
    assert v["status"] == "pending_consultant" and any("컨설턴트 요청: 배터리 SOH 강조" in h["text"] for h in v["history"] if h["stage"] == "writer")


def test_flood_total_loss_is_not_recommended(who):
    v = start(who, "C101", "SH-1016", [])
    assert v["verdict"]["score"] == 0 and v["verdict"]["label"] == "구매 비추천" and v["needs_audit"]
    assert "과밀·전손" in vf.render_text(v["draft"])


def test_no_inspection_no_verdict(who):
    with pytest.raises(runner.RunError) as e:
        start(who, "C101", "CP-1006", [])
    assert e.value.status == 409


def test_durable_resume_after_restart(who):
    v = start(who, "C103", "SH-1005", [])
    old = runner.GRAPH
    try:
        runner.GRAPH = vf.build(SqliteSaver(sqlite3.connect(runner.CHECKPOINT_DB, check_same_thread=False)))   # 서버 재시작을 흉내
        assert runner.pending(v["run_id"])["stage"] == "consultant"
        v = decide(who, v["run_id"], "hong.appr")
        assert v["status"] == "published"
    finally:
        runner.GRAPH = old


def test_tokens_never_stored_in_checkpoint(who):
    v = start(who, "C101", "CP-1005", ["loan"])
    raw = sqlite3.connect(runner.CHECKPOINT_DB).execute("select checkpoint from checkpoints").fetchall()
    blob = b"".join(r[0] for r in raw if r[0])
    assert b"eyJ" not in blob and v["run_id"] not in vf.AGENT_TOKENS
