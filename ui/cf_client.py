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
# 로그인 창(클라이언트)이 둘이다 — 고객 앱·임직원 콘솔. 인가 서버가 역할과 창이 맞는지 확인한다(app/security/clients.py)
APP_CLIENT, DESK_CLIENT = "cafepick-app", "cafepick-desk"
ENTRY_CLIENT = {"app": APP_CLIENT, "desk": DESK_CLIENT}
# 시연 모드: 켜면 로그인 화면에 시연 계정 목록(원클릭)이 보인다. 상용 구조를 보려면 DEMO_LOGIN=0
DEMO = os.getenv("DEMO_LOGIN", "1") != "0"
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "demo1234")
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


def oauth_login(username: str, password: str, scope: str, client_id: str) -> dict:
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
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT_URI, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state, "nonce": nonce, "scope": scope, "resource": RESOURCE,
        "username": username, "password": password})
    if r.status_code != 302:
        d = r.json().get("detail", {})
        raise PermissionError(d.get("error_description") or d.get("error") if isinstance(d, dict) else str(d))
    loc = httpx.URL(r.headers["location"])
    if loc.params.get("state") != state:
        raise PermissionError("state 불일치 — CSRF 가능성으로 중단")
    code = loc.params["code"]
    steps.append(("인가 코드", f"{code[:10]}… (1회용 · 60초)"))
    r = httpx.post(f"{AS_URL}/token", timeout=10, data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                                                        "client_id": client_id, "code_verifier": verifier, "resource": RESOURCE})
    if r.status_code != 200:
        raise PermissionError(f"토큰 교환 실패: {r.json().get('detail')}")
    data = r.json()
    access = pyjwt.decode(data["access_token"], options={"verify_signature": False})
    steps.append(("access_token", f"RS256 · aud={access['aud']} · role={access.get('role')}"))
    jwks = httpx.get(f"{AS_URL}/jwks.json", timeout=10).json()
    idc = validate_id_token(data["id_token"], jwks, access["iss"], client_id, nonce)
    steps.append(("id_token", f"서명·iss·aud·exp·nonce 검증 → {idc['name']}"))
    return {"token": data["access_token"], "steps": steps, "scope": data["scope"],
            "user": {"username": idc["sub"], "name": idc["name"], "role": access.get("role"), "customer_id": access.get("customer_id", ""),
                     "title": access.get("title", "")}}


def login(username: str, password: str, entry: str) -> bool:
    """로그인: 그 창(고객 앱·임직원 콘솔)의 클라이언트로 scope 를 비워 인가받으면 인가 서버가 역할별 기본 로그인 scope 를 준다
    (화면이 인가 서버 내부의 사용자 표를 읽지 않는다). 시연 계정 버튼도 이 경로를 그대로 탄다."""
    if not username or not password:
        st.error("아이디와 비밀번호를 입력하세요")
        return False
    try:
        res = oauth_login(username, password, "", ENTRY_CLIENT[entry])
    except (PermissionError, httpx.HTTPError, KeyError) as e:
        st.error(f"로그인 실패 — {e}")
        return False
    ss.token, ss.user, ss.oauth = res["token"], res["user"], {"steps": res["steps"], "scope": res["scope"]}
    return True


def step_up(password: str) -> bool:
    """권한 상승(Day016): 비밀번호를 다시 입력받아 상승 scope 를 더한 토큰을 새로 받는다. 이 토큰은 10분만 유효하다."""
    role = ss.user["role"]
    try:
        res = oauth_login(ss.user["username"], password, f"{LOGIN_SCOPE[role]} {STEP_UP.get(role, '')}".strip(), DESK_CLIENT)
    except (PermissionError, httpx.HTTPError) as e:
        st.error(f"권한 상승 실패 — {e}")
        return False
    ss.token, ss.user, ss.oauth = res["token"], res["user"], {"steps": res["steps"], "scope": res["scope"]}
    ss.flash = f"권한 상승 완료 — {STEP_UP.get(role)} 이(가) 담긴 새 토큰(10분 유효)을 받았습니다(step-up)"
    return True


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


def stepup_form(scope: str, key: str) -> None:
    """권한 상승은 비밀번호를 다시 입력받는다(Day016) — 로그인해 둔 화면을 다른 사람이 쓰더라도 민감 권한은 받지 못하게."""
    with st.form(f"stepup_{key}"):
        pw = st.text_input(f"비밀번호 다시 입력 — {scope} 권한 상승(10분 유효)", type="password",
                           placeholder=f"시연 모드 비밀번호 {DEMO_PASSWORD}" if DEMO else "")
        if st.form_submit_button(f"권한 상승 ({scope})", type="primary", icon=":material/key:") and step_up(pw):
            st.rerun()
