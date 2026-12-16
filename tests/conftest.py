import os

# 테스트는 항상 모의 LLM 으로 — 환경에 키가 있어도 실제 모델을 부르지 않는다(결과가 결정적이어야 한다).
# load_dotenv 는 이미 있는 환경 변수를 덮지 않으므로, app 을 import 하기 전에 빈 값으로 고정한다.
for _k in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
    os.environ[_k] = ""
# 실DB(Neon·Upstash·AuraDB)에도 붙지 않는다 — .env 에 라이브 URL 이 있으면 테스트가 운영 원장에 쓰게 된다.
# 실제 Postgres 왕복 테스트는 pgserver 임시 서버 URL 을 직접 넘긴다
for _k in ("DATABASE_URL", "CF_DATABASE_URL", "REDIS_URL", "NEO4J_URI", "CF_NEO4J_URI"):
    os.environ[_k] = ""
import shutil
import tempfile

os.environ.setdefault("CF_TODAY", "2027-06-22")        # 기준일 고정 — 커밋된 data/raw(기준일 2027-06-22)를 쓴다. app import 전에 정한다
os.environ["CF_WORKER"] = "0"
_STATE = tempfile.mkdtemp(prefix="cafepick-test-")
os.environ["CF_STATE_DIR"] = _STATE                    # 실행 원장·체크포인트·발행함·결제함은 임시 폴더에

from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi.testclient import TestClient
from jwt import PyJWK

from app.a2a import client as a2a_client
from app.a2a.partners import APPS
from app.mcp import servers
from app.security import aserver
from app.security.clients import client_for
from app.security.pkce import make_challenge, make_verifier
from app.security.tokens import inject_test_keys, use_as_client, verify

REDIRECT = aserver.REDIRECT
SCOPES = {"customer": "openid report:read report:order chat:ask",
          "consultant": "openid report:read report:review report:sign",
          "auditor": "openid report:read report:review audit:approve",
          "counselor": "openid report:read consult:read consult:write",
          "ops": "openid report:read ops:read run:create lake:read"}


def reset_partners() -> None:
    for app in APPS.values():
        app.state.faults["mode"] = "none"
    for b in a2a_client.BREAKERS.values():
        b.reset()
    servers.FAULTS["mode"] = "none"


@pytest.fixture(scope="session", autouse=True)
def wiring():
    """인가 서버·제휴사 에이전트 2곳을 프로세스 안(TestClient)으로 연결한다. 공개키만 심는다."""
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(aserver.PUBLIC_KEY, as_dict=True) | {"kid": aserver.KID, "use": "sig", "alg": "RS256"}
    inject_test_keys({aserver.KID: PyJWK.from_dict(jwk)})
    use_as_client(TestClient(aserver.app))
    for pid, app in APPS.items():
        a2a_client.TRANSPORT[pid] = (TestClient(app, base_url="http://testserver"), "http://testserver")
    reset_partners()
    yield
    shutil.rmtree(_STATE, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean():
    from app.gateway.gateway import gateway
    gateway()._counts.clear()
    reset_partners()
    yield
    reset_partners()


def mint(username: str, scope: str | None = None) -> str:
    u = aserver.USERS[username]
    return aserver.issue_token({"username": username, **u}, client_for(u["role"]), scope or SCOPES[u["role"]])


def service() -> str:
    return aserver.issue_token({"username": "svc:cafepick-worker", "name": "분석 작업자", "role": "service"}, "cafepick-worker",
                               "ops:read run:create")


@pytest.fixture()
def who():
    """(Principal, 토큰) 을 만든다. 'svc' 는 분석 작업자 서비스 계정."""
    def _w(username: str, scope: str | None = None):
        t = service() if username == "svc" else mint(username, scope)
        p, _ = verify(t)
        return p, t
    return _w


@pytest.fixture(scope="session")
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth():
    from app.main import bucket
    bucket.reset()

    def _h(username: str, scope: str | None = None):
        return {"Authorization": f"Bearer {mint(username, scope)}"}
    return _h


@pytest.fixture(scope="session")
def as_client():
    return TestClient(aserver.app)


def pkce_flow(as_client, username="hong.cons", scope=SCOPES["consultant"], nonce="n-1", verifier=None, password=None, client_id=None, **over):
    v = verifier or make_verifier()
    client_id = client_id or client_for(aserver.USERS.get(username, {}).get("role", "customer"))
    data = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "s",
            "code_challenge": make_challenge(v), "code_challenge_method": "S256", "scope": scope,
            "resource": aserver.RESOURCE, "username": username, "password": password or aserver.settings.demo_password, "nonce": nonce, **over}
    r = as_client.post("/authorize", data=data, follow_redirects=False)
    if r.status_code != 302:
        return v, r, None
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    t = as_client.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                       "client_id": client_id, "code_verifier": v, "resource": aserver.RESOURCE})
    return v, r, t
