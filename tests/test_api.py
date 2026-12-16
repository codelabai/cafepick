"""리소스 API — 공개 점포·인증 실패·PRM·step-up·고객 흐름·권역 범위·상담·운영·SSE·웹훅. (Day006~016, Day107)"""
import json


def test_public_shops_and_overview(client):
    r = client.get("/shops").json()
    assert len(r["items"]) == 18 and "description" not in r["items"][0]          # 중개사 광고 문구는 목록에 싣지 않는다
    d = client.get("/shops/SH-1001").json()
    assert d["survey_summary"]["exists"] and d["survey_summary"]["review_pages"] == [3]
    assert client.get("/districts").json()["items"][0]["cafe_count"] > 0 and len(client.get("/districts").json()["items"]) == 12
    ov = client.get("/public/overview").json()
    assert ov["mcp_servers"] == 7 and ov["partners"] == 2 and ov["price_won"] == 49000


def test_auth_failures_and_prm(client, auth):
    r = client.get("/me")
    assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
    assert client.get("/.well-known/oauth-protected-resource").json()["authorization_servers"]
    r = client.get("/audit", headers=auth("park.qa"))
    assert r.status_code == 403 and 'scope="' in r.headers["www-authenticate"] and "audit:read" in r.headers["www-authenticate"]
    assert client.get("/audit", headers=auth("park.qa", "openid report:read report:review audit:approve audit:read")).status_code == 200
    assert client.post("/ops/a2a/fault", json={"partner": "daonbank", "mode": "slow"}, headers=auth("choi.ops")).status_code == 403


def test_customer_flow_via_api(client, auth):
    h = auth("dojeon")
    r = client.post("/orders", json={"shop_id": "SH-1001", "consents": ["loan"], "agree": True}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "pending_consultant"
    assert r.json()["payment"]["amount"] == 49000
    rid = r.json()["run_id"]
    assert client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=h).status_code == 403   # 고객은 서명 권한 없음
    d = client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=auth("hong.cons"))
    assert d.status_code == 200 and d.json()["status"] == "pending_audit"      # SH-1001 은 판독 불가 페이지 → 2차 확인(제10조)
    d2 = client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=auth("park.qa"))
    assert d2.status_code == 200 and d2.json()["status"] == "published"
    reps = client.get("/my/reports", headers=h).json()["reports"]
    assert any(x["run_id"] == rid and not x["awaiting"] for x in reps)
    assert all(x["customer_id"] == "C202" for x in client.get("/my/reports", headers=auth("sohee")).json()["reports"])
    sharing = client.get("/my/sharing", headers=h).json()["items"]
    assert sharing[0]["provider"] == "다온은행" and "credit_band" in sharing[0]["fields"] and "name" not in sharing[0]["fields"]
    pays = client.get("/my/payments", headers=h).json()["items"]
    assert pays[0]["amount"] == 49000 and pays[0]["refund"] is None            # 발행됐으므로 환불 없음(약관 제2조)


def test_customers_reread_after_external_write(client, auth):
    """가입·프로필 저장은 인가 서버(별도 프로세스)가 profiles.json 을 고친다 — API 프로세스가 캐시만 보고
    가입 고객을 '없는 고객'으로 거절하지 않아야 한다(2026-12-15 라이브 장애)."""
    from app.config import settings
    from app.domain import customers
    customers()                                                   # 캐시 프라이밍
    path = settings.data_dir / "raw" / "customers" / "profiles.json"
    backup = path.read_bytes()
    try:
        rows = json.loads(backup)
        rows["C999"] = {"customer_id": "C999", "username": "ext-write", "name": "외부기록"}
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        assert "C999" in customers()
    finally:
        path.write_bytes(backup)
    assert "C999" not in customers()


def test_order_guards(client, auth):
    assert client.post("/orders", json={"shop_id": "SH-1004", "agree": True}, headers=auth("sohee")).status_code == 400   # 실사 미등록
    assert client.post("/orders", json={"shop_id": "SH-1002", "agree": False}, headers=auth("sohee")).status_code == 400  # 약관 미동의
    assert client.post("/orders", json={"shop_id": "SH-1002", "agree": True}, headers=auth("kim.cons")).status_code == 403  # 직원은 주문 불가


def test_cancel_order_is_idempotent(client, auth):
    from app.mcp.servers import _read
    h = auth("gogyeol")
    rid = client.post("/orders", json={"shop_id": "SH-1005", "consents": [], "agree": True}, headers=h).json()["run_id"]
    first = client.post(f"/orders/{rid}/cancel", headers=h)
    second = client.post(f"/orders/{rid}/cancel", headers=h)
    assert first.status_code == second.status_code == 200
    assert len([r for r in _read("cancels") if r["run_id"] == rid]) == 1
    assert len([r for r in _read("refunds") if r["run_id"] == rid]) == 1
    assert second.json()["refund"].get("duplicate")


def test_cancel_order_stops_when_publication_wins_race(client, auth):
    """주문 상태를 읽은 뒤 발행이 먼저 원장에 들어간 경합에서는 취소·환불을 기록하지 않는다."""
    from app.mcp.servers import _append, _read
    h = auth("gogyeol")
    rid = client.post("/orders", json={"shop_id": "SH-1005", "consents": [], "agree": True}, headers=h).json()["run_id"]
    _append("published", {"report_id": "RPT-RACE-" + rid[-4:], "run_id": rid, "customer_id": "C203", "shop_id": "SH-1005",
                          "report_hash": "race", "title": "경합 시연", "published_at": "2027-06-22T12:00:00"})
    r = client.post(f"/orders/{rid}/cancel", headers=h)
    assert r.status_code == 409
    assert not [x for x in _read("cancels") if x["run_id"] == rid]
    assert not [x for x in _read("refunds") if x["run_id"] == rid]


def test_reject_triggers_full_refund(client, auth):
    r = client.post("/orders", json={"shop_id": "SH-1002", "consents": [], "agree": True}, headers=auth("sohee"))
    rid = r.json()["run_id"]
    d = client.post(f"/runs/{rid}/decision", json={"action": "reject", "comment": "근거 부족"}, headers=auth("kim.cons"))
    assert d.status_code == 200 and d.json()["status"] == "refunded"
    pay = client.get("/my/payments", headers=auth("sohee")).json()["items"][0]
    assert pay["refund"] and pay["refund"]["amount"] == 49000 and "근거 부족" in pay["refund"]["reason"]


def test_report_line_scoped_by_zone(client, auth):
    client.post("/orders", json={"shop_id": "SH-1002", "consents": [], "agree": True}, headers=auth("sohee"))
    kim = {r["shop_id"] for r in client.get("/runs", headers=auth("kim.cons")).json()["runs"]}
    hong = {r["shop_id"] for r in client.get("/runs", headers=auth("hong.cons")).json()["runs"]}
    assert "SH-1002" in kim and "SH-1002" not in hong and not (kim & hong)      # 권역 배정이 조회 범위를 정한다
    rid = next(r["run_id"] for r in client.get("/runs", headers=auth("kim.cons")).json()["runs"] if r["shop_id"] == "SH-1002")
    assert client.get(f"/runs/{rid}", headers=auth("hong.cons")).status_code == 404          # 다른 권역 실행은 '없음'
    assert client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=auth("hong.cons")).status_code == 404
    assert client.get(f"/runs/{rid}/trace", headers=auth("kim.cons")).json()["tree"]
    assert client.get("/runs", headers=auth("sohee")).status_code == 403
    row = next(r for r in client.get("/runs", headers=auth("kim.cons")).json()["runs"] if r["shop_id"] == "SH-1002")
    assert row["district_name"] == "연남동" and row["zone"]                  # 점포 원장엔 상권 코드만 — 이름이 비어 나오던 버그


def test_counselor_tickets(client, auth):
    client.post("/chat", json={"question": "상담사 연결해 주세요"}, headers=auth("gogyeol"))
    t = client.get("/tickets", headers=auth("lee.cs")).json()["tickets"]
    assert t and t[0]["customer"] == "고결"
    assert client.post(f"/tickets/{t[0]['id']}/close", json={"memo": "통화 완료"}, headers=auth("lee.cs")).json()["ok"]
    assert client.get("/tickets", headers=auth("kim.cons")).status_code == 403


def test_ops_endpoints(client, auth):
    h = auth("choi.ops")
    o = client.get("/ops/overview", headers=h).json()
    assert set(o["a2a"]) == {"daonbank", "mocafe"}
    a = client.get("/ops/a2a", headers=h).json()["partners"]
    assert a["daonbank"]["card"]["provider"] == "다온은행" and a["mocafe"]["card"]["provider"] == "모카빈"
    assert a["daonbank"]["trust"]["allowed_skills"] == ["loan_quote"] and a["mocafe"]["trust"]["fields"] == ["concept", "pyeong"]
    g = client.get("/ops/gateway", headers=h).json()
    assert len(g["registry"]) == 22 and all(x["status"] == "trusted" for x in g["attestation"].values())
    kg = client.post("/ops/kg", json={"question": "폐점률 낮은 프랜차이즈 알려줘"}, headers=h).json()
    assert len(kg["results"][0]["rows"]) == 2 and kg["dot"].startswith("digraph")
    lk = client.get("/ops/lake", headers=h).json()
    assert lk["max_class"] == "internal" and not any(d["class"] == "restricted" for d in lk["documents"])
    admin = auth("choi.ops", "openid report:read ops:read run:create lake:read ops:admin")
    assert client.post("/ops/commerce/fault", json={"mode": "publish_fail"}, headers=admin).json()["faults"]["mode"] == "publish_fail"
    client.post("/ops/commerce/fault", json={"mode": "none"}, headers=admin)
    assert client.post("/ops/a2a/fault", json={"partner": "mocafe", "mode": "slow"}, headers=admin).json()["faults"]["mode"] == "slow"


def test_sse_stream(client, auth):
    with client.stream("POST", "/orders/stream", json={"shop_id": "SH-1005", "consents": ["franchise"], "agree": True},
                       headers=auth("gogyeol")) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    nodes = [e["node"] for e in events if e["event"] == "node"]
    assert {"plan", "surveyor", "analyst", "financier", "partner", "judge", "writer", "critic"} <= set(nodes)
    assert events[-1]["event"] == "done" and events[-1]["verdict"] == "창업 추천"


def test_webhook_signature(client):
    body = json.dumps({"id": "t9", "status": {"state": "completed"}, "artifacts": []}).encode()
    assert client.post("/a2a/webhook", content=body, headers={"X-A2A-Signature": "0" * 64, "X-A2A-Partner": "daonbank"}).status_code == 401


def test_order_refunds_when_analysis_crashes(client, auth, monkeypatch):
    """결제 후 분석이 RunError 가 아닌 예외(Gateway 비활성 Tool 등)로 죽어도 결제 대금은 돌아가야 한다 — 예전엔 RunError 만 환불했다."""
    from app.gateway.gateway import gateway
    from app.mcp.servers import _read
    monkeypatch.setattr(gateway().registry["customer.get_profile"], "enabled", False)
    before = {p["run_id"] for p in _read("payments")}
    r = client.post("/orders", json={"shop_id": "SH-1005", "consents": [], "agree": True}, headers=auth("gogyeol"))
    assert r.status_code == 502 and "환불" in r.json()["detail"]
    rid = next(p["run_id"] for p in _read("payments") if p["run_id"] not in before)
    assert [x for x in _read("refunds") if x["run_id"] == rid]


def test_health_reports_boot_build_not_disk_build(client, monkeypatch):
    """푸시로 디스크 코드가 바뀌어도 옛 프로세스는 기동 시점 해시를 보고해야 화면(boot_api)이 재기동한다(2026-12-16 좀비 API)."""
    from app import buildsig, main
    monkeypatch.setattr(buildsig, "code_hash", lambda root=None: "new-code-on-disk")
    body = client.get("/health").json()
    assert body["build"] == main.BUILD != "new-code-on-disk" and body["build_at"] == "boot"


OPS_ADMIN = "openid report:read ops:read run:create lake:read ops:admin"


def test_ops_overnight_button_processes_once_with_partner_quotes(client, auth, monkeypatch):
    """운영 콘솔 '밤사이 주문 처리' — 작업자 권한으로 돌아 고객이 동의한 제휴 견적까지 붙고, 두 번 눌러도 한 번만 처리된다."""
    from app import domain
    real = domain.data()
    order = {"customer_id": "C201", "shop_id": "SH-1016", "consents": ["loan"], "ordered_at": "2027-06-21T23:40:00", "concept": "브런치 카페"}
    monkeypatch.setattr(domain, "data", lambda: real | {"requests": [order]})
    h = auth("choi.ops")
    before = client.get("/ops/jobs", headers=h).json()["orders"]
    assert before[0]["run_id"] is None and before[0]["customer"] == "나도전"
    assert client.post("/ops/jobs", headers=auth("kim.cons")).status_code == 403            # 컨설턴트는 못 누른다
    r = client.post("/ops/jobs", headers=h).json()
    assert len(r["processed"]) == 1 and r["orders"][0]["status"] == "pending_consultant" and r["orders"][0]["score"]
    v = client.get(f"/runs/{r['orders'][0]['run_id']}", headers=h).json()
    assert (v.get("quotes") or {}).get("loan", {}).get("partner") == "daonbank"                                         # 운영자 토큰이 아니라 작업자 토큰 → 동의 견적 포함
    assert client.post("/ops/jobs", headers=h).json()["processed"] == []                     # 이미 처리한 주문은 다시 결제·분석하지 않는다


def test_demo_reset_archives_today_and_refunds_unpublished(client, auth, monkeypatch):
    """시연 초기화 — step-up(ops:admin) 필요. 오늘 판 실행을 보관하고 발행 전 결제는 환불, 처리 기록을 지워 같은 주문을 다시 처리할 수 있다."""
    from app.agents import runner
    from app.mcp.servers import _read
    rid = client.post("/orders", json={"shop_id": "SH-1005", "consents": [], "agree": True}, headers=auth("gogyeol")).json()["run_id"]
    runner.STORE.mark_job(f"{runner.settings.today}:C203:SH-9999", rid)
    assert client.post("/ops/demo/reset", headers=auth("choi.ops")).status_code == 403      # step-up 없이는 안 된다
    out = client.post("/ops/demo/reset", headers=auth("choi.ops", OPS_ADMIN)).json()
    assert out["archived"] >= 1 and out["refunded"] >= 1
    assert runner.STORE.get(rid)["status"] == "archived"
    assert [x for x in _read("refunds") if x["run_id"] == rid]                               # 결제는 돌려준다
    assert rid not in [r["run_id"] for r in client.get("/runs", headers=auth("choi.ops")).json()["runs"]]
    assert client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=auth("hong.cons")).status_code == 409   # 환불된 실행은 발행 불가
    assert runner.STORE.job_done(f"{runner.settings.today}:C203:SH-9999") is None
