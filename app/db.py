"""PostgreSQL 영속 계층 — 가입 계정 원장 · 고객 프로필. (2026-12-15 라이브 가입 정보 유실 대응)

Streamlit Cloud 는 재부팅·재배포 때 컨테이너 로컬 파일이 git 상태로 초기화된다.
가입 계정(registered_users.json)과 프로필(profiles.json)을 파일에만 두면 재부팅 순간 사라지고,
날짜별 state/live 폴더 구조라 재부팅이 없어도 자정을 넘기면 사라진다.

DATABASE_URL(Neon 무료 Postgres 권장)이 잡혀 있으면 두 데이터를 PostgreSQL 에 둔다.
없으면 로컬 데모용으로 기존 JSON 파일 방식을 그대로 쓴다 — 테스트는 항상 파일 경로다.

연결은 호출마다 열고 닫는다(풀 없음). 가입·프로필 저장은 분당 몇 건 이하의 데모 트래픽이라
연결 비용이 무시할 수준이고, Neon 의 autosuspend 와도 충돌하지 않는다.
"""
from __future__ import annotations

import logging
import os
import time

log = logging.getLogger("cafepick.db")

URL = os.getenv("DATABASE_URL", "").strip()
PROFILES_TTL = 5.0          # 가입 직후 주문까지 보통 수십 초가 걸리므로 5초 캐시로 충분하다
_SCHEMA = ("CREATE TABLE IF NOT EXISTS cf_users("
           " username text PRIMARY KEY, pw text NOT NULL, rec jsonb NOT NULL,"
           " created_at timestamptz NOT NULL DEFAULT now())",
           "CREATE TABLE IF NOT EXISTS cf_profiles("
           " customer_id text PRIMARY KEY, profile jsonb NOT NULL,"
           " updated_at timestamptz NOT NULL DEFAULT now())")

_ready = False
_profiles_cache: dict = {"at": 0.0, "rows": {}}


def enabled() -> bool:
    return bool(URL)


def _conn():
    import psycopg
    return psycopg.connect(URL, autocommit=True, connect_timeout=10)


def _ensure() -> None:
    global _ready
    if _ready:
        return
    with _conn() as c:
        for ddl in _SCHEMA:
            c.execute(ddl)
    _ready = True
    log.info("postgres schema ready")


def save_user(username: str, pw: str, rec: dict) -> None:
    """계정 1건을 넣거나 덮어쓴다. pw 는 PBKDF2 해시(평문 아님)."""
    from psycopg.types.json import Jsonb
    _ensure()
    with _conn() as c:
        c.execute("INSERT INTO cf_users(username, pw, rec) VALUES(%s, %s, %s)"
                  " ON CONFLICT(username) DO UPDATE SET pw = EXCLUDED.pw, rec = EXCLUDED.rec",
                  (username, pw, Jsonb(rec)))


def load_users() -> list[dict]:
    """전체 계정을 돌려준다 — [{'username':…, 'pw':…, ...rec}]."""
    _ensure()
    with _conn() as c:
        rows = c.execute("SELECT username, pw, rec FROM cf_users").fetchall()
    return [{"username": u, "pw": pw, **rec} for u, pw, rec in rows]


def find_user(username: str) -> dict | None:
    """계정 1건 조회 — API 프로세스의 표시 이름 변환용 읽기 전용 통로."""
    if not enabled():
        return None
    try:
        _ensure()
        with _conn() as c:
            r = c.execute("SELECT pw, rec FROM cf_users WHERE username = %s", (username,)).fetchone()
    except Exception as e:                      # 읽기 실패가 화면을 죽이지는 않게
        log.warning("find_user 실패(%s): %s", username, e)
        return None
    return ({"pw": r[0], **r[1]} if r else None)


def save_profile(customer_id: str, profile: dict) -> None:
    from psycopg.types.json import Jsonb
    _ensure()
    with _conn() as c:
        c.execute("INSERT INTO cf_profiles(customer_id, profile) VALUES(%s, %s)"
                  " ON CONFLICT(customer_id) DO UPDATE SET profile = EXCLUDED.profile, updated_at = now()",
                  (customer_id, Jsonb(profile)))
    _profiles_cache["at"] = 0.0                 # 방금 쓴 값이 바로 보이게


def profiles() -> dict[str, dict]:
    """가입 고객 프로필 전체. 5초 TTL 캐시 — 시드 프로필(C201~)은 파일이 원천이고 여기엔 가입분만 있다."""
    if time.time() - _profiles_cache["at"] < PROFILES_TTL:
        return dict(_profiles_cache["rows"])
    try:
        _ensure()
        with _conn() as c:
            rows = c.execute("SELECT customer_id, profile FROM cf_profiles").fetchall()
    except Exception as e:
        log.warning("profiles 읽기 실패 — 캐시 유지: %s", e)
        return dict(_profiles_cache["rows"])
    _profiles_cache.update(at=time.time(), rows={cid: p for cid, p in rows})
    return dict(_profiles_cache["rows"])
