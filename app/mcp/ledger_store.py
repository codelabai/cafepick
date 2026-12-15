"""commerce 주문·결제·발행·환불 원장 저장소.

기본은 날짜별 JSONL 파일(교육용 무설치 모드), `CF_DATABASE_URL`이 있으면 Postgres의 append-only
`commerce_events` 테이블을 쓴다. 공개 인터페이스는 둘 다 `read/first/append/rewrite`로 같게 유지해
MCP Tool 쪽 코드가 저장소를 알 필요가 없게 한다.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path

from ..config import settings
from ..db import canonical_event_key, connect_postgres, pg_retry

KINDS = {"payments", "published", "refunds", "cancels"}
# payload의 같은 값을 컬럼 인덱스로 찾을 수 있게 한 조회 키다. 자연키 유니크 제약과 같은 기준을 쓴다.
KEY_COLUMNS = {("payments", "run_id"): "run_id", ("payments", "payment_id"): "record_id",
               ("published", "run_id"): "run_id", ("published", "report_id"): "record_id",
               ("refunds", "run_id"): "run_id", ("refunds", "refund_id"): "record_id", ("refunds", "payment_id"): "subject_id",
               ("cancels", "run_id"): "run_id"}


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def event_parts(kind: str, rec: dict) -> dict:
    """commerce_events의 검색·무결성 컬럼을 payload에서 뽑는다."""
    if kind not in KINDS:
        raise ValueError(f"unknown commerce ledger kind: {kind}")
    record_id = {"payments": rec.get("payment_id"), "published": rec.get("report_id"),
                 "refunds": rec.get("refund_id"), "cancels": None}.get(kind)
    return {"kind": kind, "event_key": canonical_event_key(rec), "record_id": record_id,
            "subject_id": rec.get("payment_id") if kind == "refunds" else None,
            "run_id": rec.get("run_id") or "", "customer_id": rec.get("customer_id"),
            "shop_id": rec.get("shop_id"), "amount": rec.get("amount"),
            "recorded_at": rec.get("at") or rec.get("published_at") or _now(), "payload": dict(rec)}


class JsonlCommerceStore:
    backend = "jsonl"

    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir or settings.state_dir
        self.lock = threading.Lock()

    def _path(self, kind: str) -> Path:
        if kind not in KINDS:
            raise ValueError(f"unknown commerce ledger kind: {kind}")
        return self.state_dir / f"{kind}.jsonl"

    def read(self, kind: str) -> list[dict]:
        p = self._path(kind)
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()] if p.exists() else []

    def first(self, kind: str, field: str, value: str) -> dict | None:
        return next((r for r in self.read(kind) if r.get(field) == value), None)

    def append(self, kind: str, rec: dict) -> dict:
        with self.lock, self._path(kind).open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return dict(rec)

    def rewrite(self, kind: str, rows: list[dict]) -> None:
        with self.lock:
            self._path(kind).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


class PostgresCommerceStore:
    backend = "postgres"

    def __init__(self, database_url: str | None = None):
        self.database_url = database_url
        self.conn = connect_postgres(database_url)
        self.lock = threading.Lock()

    def _locked(self, fn):
        """잠금 안에서 실행하고, Neon 이 연결을 끊었으면 한 번 다시 접속해 재시도한다."""
        with self.lock:
            return pg_retry(self, self.database_url, fn)

    def _rollback(self) -> None:
        if not self.conn.closed:
            self.conn.rollback()

    @staticmethod
    def _json(rec: dict):
        from psycopg.types.json import Jsonb
        return Jsonb(rec)

    def read(self, kind: str) -> list[dict]:
        if kind not in KINDS:
            raise ValueError(f"unknown commerce ledger kind: {kind}")
        rows = self._locked(lambda: self.conn.execute("SELECT payload FROM commerce_events WHERE kind=%s ORDER BY seq", (kind,)).fetchall())
        return [dict(r["payload"]) for r in rows]

    def first(self, kind: str, field: str, value: str) -> dict | None:
        """자연키 조회는 run_id/record_id/subject_id 인덱스를 타게 한다(원장 전체 스캔 방지)."""
        if kind not in KINDS:
            raise ValueError(f"unknown commerce ledger kind: {kind}")
        col = KEY_COLUMNS.get((kind, field))
        if col is None:
            return next((r for r in self.read(kind) if r.get(field) == value), None)
        row = self._locked(lambda: self.conn.execute(f"SELECT payload FROM commerce_events WHERE kind=%s AND {col}=%s ORDER BY seq LIMIT 1",
                                                     (kind, value)).fetchone())
        return dict(row["payload"]) if row else None

    def _by_event_key(self, event_key: str) -> dict | None:
        row = self.conn.execute("SELECT payload FROM commerce_events WHERE event_key=%s", (event_key,)).fetchone()
        return dict(row["payload"]) if row else None

    def _natural_duplicate(self, kind: str, rec: dict) -> dict | None:
        """같은 비즈니스 키로 이미 커밋된 원장 이벤트를 찾는다(멱등 재시도)."""
        if kind in ("payments", "published"):
            row = self.conn.execute("SELECT payload FROM commerce_events WHERE kind=%s AND run_id=%s ORDER BY seq LIMIT 1",
                                    (kind, rec.get("run_id") or "")).fetchone()
        elif kind == "refunds":
            row = self.conn.execute("SELECT payload FROM commerce_events WHERE kind='refunds' AND subject_id=%s ORDER BY seq LIMIT 1",
                                    (rec.get("payment_id") or "",)).fetchone()
        else:
            row = self.conn.execute("SELECT payload FROM commerce_events WHERE kind='cancels' AND run_id=%s ORDER BY seq LIMIT 1",
                                    (rec.get("run_id") or "",)).fetchone()
        return dict(row["payload"]) if row else None

    def append(self, kind: str, rec: dict) -> dict:
        part = event_parts(kind, dict(rec))
        cols = ("kind", "event_key", "record_id", "subject_id", "run_id", "customer_id", "shop_id", "amount", "recorded_at", "payload")
        vals = tuple(part[c] if c != "payload" else self._json(part["payload"]) for c in cols)
        sql = (f"INSERT INTO commerce_events({', '.join(cols)}) VALUES({', '.join(['%s'] * len(cols))}) "
               "ON CONFLICT (event_key) DO NOTHING RETURNING seq")
        def go():
            try:
                row = self.conn.execute(sql, vals).fetchone()
                if row is None:      # 완전히 같은 payload를 다시 이관/재시도한 경우
                    existing = self._by_event_key(part["event_key"]) or dict(rec)
                    self.conn.commit()
                    return existing | {"duplicate": True}
                self.conn.commit()
                return dict(rec)
            except Exception as e:
                self._rollback()
                if e.__class__.__name__ == "UniqueViolation":
                    existing = self._natural_duplicate(kind, rec)
                    if existing:
                        return existing | {"duplicate": True}
                raise
        return self._locked(go)

    def rewrite(self, kind: str, rows: list[dict]) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown commerce ledger kind: {kind}")
        cols = ("kind", "event_key", "record_id", "subject_id", "run_id", "customer_id", "shop_id", "amount", "recorded_at", "payload")
        sql = f"INSERT INTO commerce_events({', '.join(cols)}) VALUES({', '.join(['%s'] * len(cols))})"
        def go():
            try:
                with self.conn.transaction():
                    self.conn.execute("DELETE FROM commerce_events WHERE kind=%s", (kind,))
                    for rec in rows:
                        part = event_parts(kind, dict(rec))
                        self.conn.execute(sql, tuple(part[c] if c != "payload" else self._json(part["payload"]) for c in cols))
            except Exception:
                self._rollback()
                raise
        self._locked(go)


_STORE = None
_STORE_LOCK = threading.Lock()


def commerce_store():
    """설정된 commerce 원장 저장소를 늦게 만든다(테스트에서는 파일, 운영 Postgres는 실패를 숨기지 않음)."""
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = PostgresCommerceStore(settings.database_url) if settings.database_url else JsonlCommerceStore()
    return _STORE
