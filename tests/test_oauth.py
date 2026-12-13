"""OAuth 2.1 + PKCE + OIDC · scope 상한 · 토큰 교환(OBO) · 승인 토큰 발급 규칙. (Day009~017)"""
import jwt

from app.security import aserver
from app.security.oidc import validate_id_token
from tests.conftest import SCOPES, pkce_flow

GW = aserver.GATEWAY
AGENT = " ".join(sorted(aserver.AGENT_SCOPES))


def test_pkce_code_once_and_id_token(as_client):
    v, r, t = pkce_flow(as_client, "dojeon", SCOPES["customer"], nonce="n-9")
    assert t.status_code == 200
    jwks = as_client.get("/jwks.json").json()
    assert validate_id_token(t.json()["id_token"], jwks, aserver.ISSUER, aserver.CLIENT_ID, "n-9")["name"] == "나도전"
    code = r.headers["location"].split("code=")[1].split("&")[0]
    again = as_client.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": aserver.REDIRECT,
                                           "client_id": aserver.CLIENT_ID, "code_verifier": v, "resource": aserver.RESOURCE})
    assert again.status_code == 400                                                   # 코드는 1회용


def test_scope_ceiling_and_step_up(as_client):
    _, r, _ = pkce_flow(as_client, "dojeon", "openid report:read report:sign")
    assert r.status_code == 400 and "report:sign" in r.json()["detail"]["error_description"]
    _, r, t = pkce_flow(as_client, "choi.ops", SCOPES["ops"] + " ops:admin")
    assert t.status_code == 200 and "ops:admin" in t.json()["scope"]
    _, r, _ = pkce_flow(as_client, "hong.cons", SCOPES["consultant"] + " audit:read")
    assert r.status_code == 400


def _xchg(as_client, sub, scope, **extra):
    return as_client.post("/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange", "client_id": "cafepick-api",
                                          "client_secret": aserver.API_SECRET, "subject_token": sub, "audience": GW, "scope": scope} | extra)


def test_agent_token_carries_consent_only_for_customer(as_client):
    from tests.conftest import mint
    r = _xchg(as_client, mint("dojeon"), AGENT, consent='["loan"]')
    claims = jwt.decode(r.json()["access_token"], options={"verify_signature": False})
    assert claims["consent"] == ["loan"] and "commerce:publish" not in claims["scope"] and claims["act"]["sub"] == "cafepick-api"
    assert _xchg(as_client, mint("hong.cons"), AGENT, consent='["loan"]').status_code == 400      # 컨설턴트가 고객 동의를 만들 수 없다
    assert _xchg(as_client, mint("dojeon"), AGENT, consent='["marketing"]').status_code == 400
    assert _xchg(as_client, mint("lee.cs"), AGENT).status_code == 400                             # 상담원은 에이전트 위임 불가


def test_approval_tokens_by_role(as_client):
    from tests.conftest import mint
    pub = '{"run_id": "RP-1", "report_hash": "' + "a" * 64 + '"}'
    assert _xchg(as_client, mint("hong.cons"), "commerce:publish commerce:refund", approval=pub).status_code == 200
    assert _xchg(as_client, mint("park.qa"), "commerce:publish commerce:refund", approval=pub).status_code == 200
    assert _xchg(as_client, mint("dojeon"), "commerce:publish commerce:refund", approval=pub).status_code == 400   # 고객은 리포트를 발행할 수 없다
    order = '{"run_id": "RP-1", "shop_id": "SH-1001", "amount": 49000}'
    r = _xchg(as_client, mint("dojeon"), "commerce:order commerce:refund", approval=order)
    claims = jwt.decode(r.json()["access_token"], options={"verify_signature": False})
    assert claims["approval"]["customer_id"] == "C201" and claims["approval"]["kind"] == "order" and claims["exp"] - claims["iat"] == 60
    assert _xchg(as_client, mint("hong.cons"), "commerce:order commerce:refund", approval=order).status_code == 400  # 컨설턴트가 고객 대신 결제 승인 불가
    assert _xchg(as_client, mint("dojeon"), "commerce:order commerce:refund", approval=pub).status_code == 400       # 금액·점포 없는 결제 승인은 무효


def test_service_token_for_worker(as_client):
    r = as_client.post("/token", data={"grant_type": "client_credentials", "client_id": "cafepick-worker", "client_secret": aserver.SERVICE_SECRET})
    assert r.status_code == 200 and r.json()["scope"] == "ops:read run:create"
    bad = as_client.post("/token", data={"grant_type": "client_credentials", "client_id": "cafepick-worker", "client_secret": "x"})
    assert bad.status_code == 401
