"""화면 ↔ API 공용: 세션 상태, API 호출, OAuth 2.1 + PKCE + OIDC 클라이언트. (Day009·010 클라이언트, Day016 step-up)"""
from __future__ import annotations

import os
import secrets

import httpx
import streamlit as st

API = os.getenv("API_URL", "http://127.0.0.1:8070")      # localhost 는 Windows 에서 IPv6 시도로 지연된다
AS_URL = os.getenv("AS_URL", "http://127.0.0.1:8071")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8072")
FRANCHISE_URL = os.getenv("FRANCHISE_URL", "http://127.0.0.1:8073")
REDIRECT_URI = "http://localhost:8571/callback"
CLIENT_ID = "cafepick-web"
RESOURCE = os.getenv("RESOURCE_URI", "https://cafepick.capick.local/api")
LOGIN_SCOPE = {"customer": "openid report:read report:order chat:ask",
               "consultant": "openid report:read report:review report:sign",
               "auditor": "openid report:read report:review audit:approve",
               "counselor": "openid report:read consult:read consult:write",
               "ops": "openid report:read ops:read run:create lake:read"}
STEP_UP = {"ops": "ops:admin", "auditor": "audit:read"}

ss = st.session_state
DEFAULTS = {"token": None, "user": None, "oauth": None, "chat": [], "flash": None, "shop": None, "rid": None,
            "page": "landing", "district": None, "notice": None}


def init_state() -> None:
    """세션마다 기본값을 채운다. 이 모듈은 프로세스당 한 번만 import 되므로 import 시점이 아니라 매 실행마다 불러야 한다."""
    for k, v in DEFAULTS.items():
        if k not in ss:
            ss[k] = list(v) if isinstance(v, list) else v


init_state()


def api(method: str, path: str, **kw) -> httpx.Response:
    headers = {"Authorization": f"Bearer {ss.token}"} if ss.token else {}
    r = httpx.request(method, f"{API}{path}", headers=headers, timeout=120, **kw)
    if r.status_code == 401 and ss.token:
        expire_session()
    return r


def get(path: str, default=None):
    try:
        r = api("GET", path)
        return r.json() if r.status_code == 200 else default
    except httpx.HTTPError:
        return default


def public(path: str, default=None):
    try:
        return httpx.get(f"{API}{path}", timeout=5).json()
    except (httpx.HTTPError, ValueError):
        return default


def oauth_login(username: str, password: str, scope: str) -> dict:
    """인가 코드 + PKCE(S256) + state + nonce, id_token 서명·aud·nonce 검증. 단계를 기록해 화면에 보여 준다.

    데모 단순화: 운영에서는 브라우저가 인가 서버 로그인 페이지로 이동한다. Streamlit Cloud 는 외부 포트가 하나라 화면 서버가 사용자 에이전트를 겸한다.
    """
    import jwt as pyjwt

    from app.security.oidc import validate_id_token
    from app.security.pkce import make_challenge, make_verifier
    verifier, state, nonce = make_verifier(), secrets.token_urlsafe(12), secrets.token_urlsafe(12)
    challenge = make_challenge(verifier)
    steps = [("PKCE", f"verifier → challenge(S256) {challenge[:14]}…")]
    r = httpx.post(f"{AS_URL}/authorize", follow_redirects=False, timeout=10, data={
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state, "nonce": nonce, "scope": scope, "resource": RESOURCE,
        "username": username, "password": password})
    if r.status_code != 302:
        d = r.json().get("detail", {})
        raise PermissionError(f"{d.get('error')}: {d.get('error_description')}" if isinstance(d, dict) else str(d))
    loc = httpx.URL(r.headers["location"])
    if loc.params.get("state") != state:
        raise PermissionError("state 불일치 — CSRF 가능성으로 중단")
    code = loc.params["code"]
    steps.append(("인가 코드", f"{code[:10]}… (1회용 · 60초)"))
    r = httpx.post(f"{AS_URL}/token", timeout=10, data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                                                        "client_id": CLIENT_ID, "code_verifier": verifier, "resource": RESOURCE})
    if r.status_code != 200:
        raise PermissionError(f"토큰 교환 실패: {r.json().get('detail')}")
    data = r.json()
    access = pyjwt.decode(data["access_token"], options={"verify_signature": False})
    steps.append(("access_token", f"RS256 · aud={access['aud']} · role={access.get('role')}"))
    jwks = httpx.get(f"{AS_URL}/jwks.json", timeout=10).json()
    idc = validate_id_token(data["id_token"], jwks, access["iss"], CLIENT_ID, nonce)
    steps.append(("id_token", f"서명·iss·aud·exp·nonce 검증 → {idc['name']}"))
    return {"token": data["access_token"], "steps": steps, "scope": data["scope"],
            "user": {"username": idc["sub"], "name": idc["name"], "role": access.get("role"), "customer_id": access.get("customer_id", ""),
                     "title": access.get("title", "")}}


def do_login(username: str, role: str, password: str = "demo1234", extra: str = "") -> bool:
    try:
        res = oauth_login(username, password, (LOGIN_SCOPE[role] + " " + extra).strip())
    except (PermissionError, httpx.HTTPError) as e:
        st.error(f"로그인 실패 — {e}")
        return False
    ss.token, ss.user, ss.oauth = res["token"], res["user"], {"steps": res["steps"], "scope": res["scope"]}
    return True


def step_up() -> None:
    role = ss.user["role"]
    if do_login(ss.user["username"], role, extra=STEP_UP.get(role, "")):
        ss.flash = f"권한 상승 완료 — {STEP_UP.get(role)} 이(가) 담긴 새 토큰을 받았습니다(step-up)"
        st.rerun()


def expire_session() -> None:
    """액세스 토큰이 만료·무효(401)면 세션을 비우고 로그인 화면으로 보낸다(원시 오류 JSON 노출 방지)."""
    for k in ("token", "user", "oauth", "flash", "shop", "rid"):
        ss[k] = None
    ss.page, ss.chat, ss.notice = "login", [], "로그인 유효 시간(1시간)이 지났습니다. 다시 로그인해 주세요."
    st.rerun()


def logout() -> None:
    for k in ("token", "user", "oauth", "flash", "shop", "rid"):
        ss[k] = None
    ss.page = "landing"
    ss.chat = []
    st.rerun()


def go(page: str, **kw) -> None:
    ss.page = page
    for k, v in kw.items():
        ss[k] = v
    st.rerun()
