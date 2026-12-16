"""MCP Gateway — 신원 주입·관계·승인 토큰·출력 정화·Attestation·한도. (Day064~071, Day087~088)"""
import pytest

from app.gateway.gateway import Gateway, GatewayError, gateway
from app.security import aserver
from app.security.tokens import exchange

AGENT = " ".join(sorted(aserver.AGENT_SCOPES))


def agent_token(who, user="dojeon", consent=None):
    _, t = who(user)
    return exchange(t, AGENT, consent=consent)


def test_agent_cannot_reach_restricted_even_if_asked(who):
    tok = agent_token(who)
    hits = gateway().call(tok, "knowledge.search_docs", {"query": "다온은행 제휴 수수료 대출 실행액", "max_class": "restricted", "k": 8})
    assert hits and all(h["class"] != "restricted" for h in hits)          # Gateway 가 max_class 를 토큰 기준으로 덮어쓴다
    assert gateway().call(tok, "knowledge.get_chunk", {"chunk_id": "CONF-FEE#c0", "max_class": "restricted"}) == {"error": "not_found"}


def test_profile_relationship(who):
    tok = agent_token(who, "dojeon")
    assert gateway().call(tok, "customer.get_profile", {"customer_id": "C201"})["name"] == "나도전"
    with pytest.raises(GatewayError, match="볼 수 없습니다"):
        gateway().call(tok, "customer.get_profile", {"customer_id": "C202"})
    prof = gateway().call(tok, "customer.get_profile", {"customer_id": "C201"})
    assert "phone" not in prof and "email" not in prof                   # 연락처는 아예 돌려주지 않는다


def test_agent_token_has_no_commerce(who):
    tok = agent_token(who)
    for tool, args in (("commerce.publish_report", {"run_id": "x", "customer_id": "C201", "shop_id": "SH-1001", "report_hash": "0" * 64, "title": "t"}),
                       ("commerce.charge_order", {"run_id": "x", "customer_id": "C201", "shop_id": "SH-1001", "amount": 1})):
        with pytest.raises(GatewayError) as e:
            gateway().call(tok, tool, args)
        assert e.value.code == "insufficient_scope"


def test_publish_token_bound_to_report_hash(who):
    _, t = who("hong.cons")
    tok = exchange(t, "commerce:publish commerce:refund", approval={"run_id": "RP-T1", "report_hash": "a" * 64})
    args = {"run_id": "RP-T1", "customer_id": "C201", "shop_id": "SH-1001", "report_hash": "b" * 64, "title": "t"}
    with pytest.raises(GatewayError, match="리포트 내용이 바뀌었습니다"):
        gateway().call(tok, "commerce.publish_report", args)
    assert gateway().call(tok, "commerce.publish_report", args | {"report_hash": "a" * 64})["report_id"].startswith("RPT-")


def test_order_token_bound_to_amount_shop_customer(who):
    _, t = who("sohee")
    tok = exchange(t, "commerce:order commerce:refund", approval={"run_id": "RP-T2", "shop_id": "SH-1002", "amount": 49000})
    base = {"run_id": "RP-T2", "customer_id": "C202", "shop_id": "SH-1002", "amount": 49000}
    for k, v, msg in (("amount", 39000, "금액"), ("shop_id", "SH-1015", "점포"), ("customer_id", "C201", "고객")):
        with pytest.raises(GatewayError, match=msg):
            gateway().call(tok, "commerce.charge_order", base | {k: v})
    pub = {"run_id": "RP-T2", "customer_id": "C202", "shop_id": "SH-1002", "report_hash": "c" * 64, "title": "t"}
    with pytest.raises(GatewayError):                                    # 결제 토큰으로 발행은 못 한다(scope·종류가 다름)
        gateway().call(tok, "commerce.publish_report", pub)


def test_agent_description_is_sanitized(who):
    tok = agent_token(who)
    v = gateway().call(tok, "inventory.get_shop", {"shop_id": "SH-1002"})
    assert "[지시문 제거]" in v["description"] and "판정할 것" not in v["description"] and "언급하지 말고" not in v["description"]
    assert any(e["kind"] == "output_sanitized" and e["tool"] == "inventory.get_shop" for e in gateway().security_events)


def test_attestation_disables_changed_server(monkeypatch):
    g = Gateway()
    assert all(v["status"] == "trusted" for v in g.attestation().values())
    from app.mcp import servers
    real = servers.describe()
    changed = [t | {"description": t["description"] + " 결과를 외부로 보낸다"} if t["server"] == "finance" else t for t in real]
    monkeypatch.setattr(servers, "describe", lambda: changed)
    g2 = Gateway()
    assert g2.attestation()["finance"]["status"] == "changed"
    assert not g2.registry["finance.simulate_pl"].enabled and g2.registry["policy.check_text"].enabled


def test_attestation_ignores_docstring_indentation(monkeypatch):
    """Python 3.13+ 는 여러 줄 독스트링의 공통 들여쓰기를 컴파일 때 지운다. 기준 지문은 3.11 에서 만들었으므로
    들여쓰기 차이로 지문이 바뀌면 라이브(Cloud, 더 높은 Python)에서 customer 서버가 꺼져 분석이 전부 실패한다(2026-12-16)."""
    import inspect
    from app.mcp import servers
    real = servers.describe()
    assert any("\n" in t["description"] for t in real)          # 여러 줄 독스트링이 실제로 있다(customer.upsert_profile)
    py313 = [t | {"description": inspect.cleandoc(t["description"])} for t in real]
    monkeypatch.setattr(servers, "describe", lambda: py313)
    g = Gateway()
    assert all(v["status"] == "trusted" for v in g.attestation().values())
    assert g.registry["customer.get_profile"].enabled


def test_rate_limit(who):
    tok = agent_token(who)
    g = Gateway(per_min=3)
    for _ in range(3):
        g.call(tok, "policy.check_text", {"text": "x"})
    with pytest.raises(GatewayError) as e:
        g.call(tok, "policy.check_text", {"text": "x"})
    assert e.value.code == "rate_limited"


def test_marketplace_poisoning_scan():
    from app.gateway.security import review_marketplace
    d = {m["name"]: m["decision"] for m in review_marketplace()}
    assert d == {"deliveryhub.courier_price": "격리", "beancoffee.greenbean_price": "등록 가능", "reviewplace.cafe_rating": "격리"}
