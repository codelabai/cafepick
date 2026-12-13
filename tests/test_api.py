"""리소스 API — 공개 점포·인증 실패·PRM·step-up·고객 흐름·검차 라인 범위·상담·운영·SSE·웹훅. (Day006~016, Day107)"""
import json


def test_public_listing_and_overview(client):
    r = client.get("/listings").json()
    assert len(r["items"]) == 20 and "description" not in r["items"][0]
    d = client.get("/listings/SH-1003").json()
    assert d["inspection_summary"]["exists"] and d["recalls"][0]["recall"] == "RC-2024-031"
    assert client.get("/public/overview").json()["mcp_servers"] == 7


def test_auth_failures_and_prm(client, auth):
    r = client.get("/me")
    assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
    assert client.get("/.well-known/oauth-protected-resource").json()["authorization_servers"]
    r = client.get("/audit", headers=auth("park.qa"))
    assert r.status_code == 403 and 'scope="' in r.headers["www-authenticate"] and "audit:read" in r.headers["www-authenticate"]
    assert client.get("/audit", headers=auth("park.qa", "openid report:read report:review audit:approve audit:read")).status_code == 200
    assert client.post("/ops/a2a/fault", json={"partner": "daonbank", "mode": "slow"}, headers=auth("choi.ops")).status_code == 403


def test_customer_flow_via_api(client, auth):
    h = auth("gogyeol")
    r = client.post("/verdicts", json={"vid": "SH-1005", "consents": ["insurance"]}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "pending_consultant"
    rid = r.json()["run_id"]
    assert client.post("/verdicts", json={"vid": "SH-1005"}, headers=auth("hong.appr")).status_code == 403
    d = client.post(f"/runs/{rid}/decision", json={"action": "approve"}, headers=auth("hong.appr"))
    assert d.status_code == 200 and d.json()["status"] == "published"
    reps = client.get("/my/reports", headers=h).json()["reports"]
    assert any(x["run_id"] == rid and x["awaiting"] for x in reps)
    assert all(x["customer_id"] == "C101" for x in client.get("/my/reports", headers=auth("dojeon")).json()["reports"])
    sharing = client.get("/my/sharing", headers=h).json()["items"]
    assert sharing[0]["provider"] == "모카빈" and "age_band" in sharing[0]["fields"] and "name" not in sharing[0]["fields"]
    r = client.post(f"/runs/{rid}/deal", json={"action": "reserve"}, headers=h)
    assert r.json()["status"] == "reserved"


def test_inspection_line_scoped_by_branch(client, auth):
    client.post("/verdicts", json={"vid": "SH-1001", "consents": []}, headers=auth("dojeon"))
    kim = {r["vid"] for r in client.get("/runs", headers=auth("hong.cons")).json()["runs"]}
    hong = {r["vid"] for r in client.get("/runs", headers=auth("hong.appr")).json()["runs"]}
    assert "SH-1001" in kim and "SH-1001" not in hong and not (kim & hong)
    rid = next(r["run_id"] for r in client.get("/runs", headers=auth("hong.cons")).json()["runs"] if r["vid"] == "SH-1001")
    assert client.get(f"/runs/{rid}", headers=auth("hong.appr")).status_code == 404          # 다른 지점 실행은 '없음'
    assert client.get(f"/runs/{rid}/trace", headers=auth("hong.cons")).json()["tree"]
    assert client.get("/runs", headers=auth("dojeon")).status_code == 403


def test_counselor_tickets(client, auth):
    client.post("/chat", json={"question": "상담원 연결해 주세요"}, headers=auth("sohee"))
    t = client.get("/tickets", headers=auth("lee.cs")).json()["tickets"]
    assert t and t[0]["customer"] == "윤소희"
    assert client.post(f"/tickets/{t[0]['id']}/close", json={"memo": "통화 완료"}, headers=auth("lee.cs")).json()["ok"]
    assert client.get("/tickets", headers=auth("hong.cons")).status_code == 403


def test_ops_endpoints(client, auth):
    h = auth("choi.ops")
    o = client.get("/ops/overview", headers=h).json()
    assert set(o["a2a"]) == {"daonbank", "mocafe"}
    a = client.get("/ops/a2a", headers=h).json()["partners"]
    assert a["daonbank"]["card"]["provider"] == "다온은행" and a["mocafe"]["trust"]["consent"] == "insurance"
    g = client.get("/ops/gateway", headers=h).json()
    assert len(g["registry"]) == 22 and all(x["status"] == "trusted" for x in g["attestation"].values())
    kg = client.post("/ops/kg", json={"question": "폐점 미조치 점포 알려줘"}, headers=h).json()
    assert len(kg["results"][0]["rows"]) == 4 and kg["dot"].startswith("digraph")
    lk = client.get("/ops/lake", headers=h).json()
    assert lk["max_class"] == "internal" and not any(d["class"] == "restricted" for d in lk["documents"])
    admin = auth("choi.ops", "openid report:read ops:read run:create lake:read ops:admin")
    assert client.post("/ops/commerce/fault", json={"mode": "price_change", "vid": "CP-1005"}, headers=admin).json()["price_override"] == {"CP-1005": 1180}
    client.post("/ops/commerce/fault", json={"mode": "none"}, headers=admin)
    assert client.post("/ops/a2a/fault", json={"partner": "mocafe", "mode": "slow"}, headers=admin).json()["faults"]["mode"] == "slow"


def test_sse_stream(client, auth):
    with client.stream("POST", "/verdicts/stream", json={"vid": "CP-1005", "consents": ["loan"]}, headers=auth("dojeon")) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    nodes = [e["node"] for e in events if e["event"] == "node"]
    assert {"plan", "inspector", "historian", "consultant", "partner", "judge", "writer", "critic"} <= set(nodes)
    assert events[-1]["event"] == "done" and events[-1]["verdict"] == "구매 추천"


def test_webhook_signature(client):
    body = json.dumps({"id": "t9", "status": {"state": "completed"}, "artifacts": []}).encode()
    assert client.post("/a2a/webhook", content=body, headers={"X-A2A-Signature": "0" * 64, "X-A2A-Partner": "daonbank"}).status_code == 401
