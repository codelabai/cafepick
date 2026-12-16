"""실행 원장·리포트 보관함·제3자 제공 내역·상담 티켓·피드백 저장소. (Day014 PostgreSQL, Day060 내구성, Day085 피드백)

기본은 SQLite 파일(app.sqlite)이다. `CF_DATABASE_URL`이 있으면 같은 인터페이스로 Postgres에 저장한다.
그래프 상태(중간 결과·대기 위치)는 LangGraph 체크포인터(checkpoints.sqlite)가, 사람이 보는 목록(분석 라인·리포트·환불)은
이 원장이 맡는다. 둘 다 서버가 재시작돼도 서명 대기 판정이 그대로 남는다.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time

from ..config import settings
from ..db import connect_postgres, pg_retry

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, customer_id TEXT, shop_id TEXT, consultant TEXT, status TEXT, mode TEXT, requested_by TEXT,
  created_at REAL, updated_at REAL, headline TEXT, verdict TEXT, score INTEGER, revisions INTEGER DEFAULT 0, issues INTEGER DEFAULT 0,
  needs_audit INTEGER DEFAULT 0, report_hash TEXT, ms REAL DEFAULT 0, log TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS reports (
  report_id TEXT PRIMARY KEY, run_id TEXT, customer_id TEXT, shop_id TEXT, published_at TEXT, report TEXT, signed_by TEXT, audited_by TEXT
);
CREATE TABLE IF NOT EXISTS sharing (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, customer_id TEXT, partner TEXT, provider TEXT, purpose TEXT, fields TEXT,
  status TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id TEXT, topic TEXT, transcript TEXT, status TEXT, memo TEXT, handled_by TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, customer_id TEXT, user TEXT, kind TEXT, score REAL, comment TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS jobs (
  job_key TEXT PRIMARY KEY, run_id TEXT, ts REAL
);
"""
STATUS_LABEL = {"running": "분석 중", "paid": "결제 완료 · 분석 대기", "pending_consultant": "컨설턴트 서명 대기", "pending_audit": "품질감사 대기",
                "published": "리포트 발행", "refunded": "반려 · 전액 환불", "reject_failed": "반려(환불 오류)", "publish_failed": "발행 실패",
                "rejected": "반려", "failed": "실패", "expired": "기한 만료 · 전액 환불", "archived": "시연 초기화로 보관"}


def _json_value(value, default):
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


class Store:
    """주문 실행·발행 리포트 원장. SQLite와 Postgres를 같은 메서드로 감싼 작은 어댑터다."""

    def __init__(self, path=None, database_url: str | None = None):
        self.database_url = settings.database_url if database_url is None else database_url
        self.pg = bool(self.database_url)
        self.lock = threading.Lock()
        if self.pg:
            self.path = None
            self.conn = connect_postgres(self.database_url)
        else:
            self.path = path or settings.state_dir / "app.sqlite"
            self.conn = sqlite3.connect(self.path, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            with self.lock:
                self.conn.executescript(SCHEMA)

    def _q(self, q: str) -> str:
        return q.replace("?", "%s") if self.pg else q

    def _json_param(self, value):
        if self.pg:
            from psycopg.types.json import Jsonb
            return Jsonb(value)
        return json.dumps(value, ensure_ascii=False)

    def _retry(self, fn):
        return pg_retry(self, self.database_url, fn) if self.pg else fn()

    def _rollback(self) -> None:
        if not (self.pg and self.conn.closed):
            self.conn.rollback()

    def _exec(self, q: str, args=()) -> None:
        def go():
            try:
                self.conn.execute(self._q(q), args)
                self.conn.commit()
            except Exception:
                self._rollback()
                raise
        with self.lock:
            self._retry(go)

    def _all(self, q: str, args=()) -> list:
        def go():
            rows = self.conn.execute(self._q(q), args).fetchall()
            if self.pg:
                self.conn.commit()          # 읽기 트랜잭션을 오래 붙들지 않는다
            return rows
        with self.lock:
            return self._retry(go)

    # ------------------------------------------------------------------ 실행 원장
    def create(self, run_id: str, customer_id: str, shop_id: str, consultant: str, mode: str, requested_by: str) -> None:
        now = time.time()
        self._exec("INSERT INTO runs(run_id, customer_id, shop_id, consultant, status, mode, requested_by, created_at, updated_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", (run_id, customer_id, shop_id, consultant, "running", mode, requested_by, now, now))

    def update(self, run_id: str, **fields) -> None:
        if not fields:
            return
        fields = dict(fields)
        if "log" in fields:
            fields["log"] = self._json_param(fields["log"])
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE runs SET {cols} WHERE run_id=?", (*fields.values(), run_id))

    def append_log(self, run_id: str, entry: dict) -> None:
        row = self.get(run_id)
        if row:
            self.update(run_id, log=row["log"] + [entry | {"ts": time.strftime("%H:%M:%S")}])

    def get(self, run_id: str) -> dict | None:
        r = self._all("SELECT * FROM runs WHERE run_id=?", (run_id,))
        return self._row(r[0]) if r else None

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["log"] = _json_value(d.get("log"), [])
        d["status_label"] = STATUS_LABEL.get(d["status"], d["status"])
        return d

    def list(self, customer_id: str | None = None, consultant: str | None = None, status: str | None = None, limit: int = 300,
             run_prefix: str | None = None, since: float | None = None, exclude: tuple[str, ...] = ()) -> list[dict]:
        q, args = "SELECT * FROM runs WHERE 1=1", []
        for col, val in (("customer_id", customer_id), ("consultant", consultant), ("status", status)):
            if val is not None:
                q += f" AND {col}=?"
                args.append(val)
        if run_prefix:
            q += " AND run_id LIKE ?"
            args.append(run_prefix + "%")
        if since is not None:
            q += " AND created_at >= ?"
            args.append(since)
        for st in exclude:
            q += " AND status <> ?"
            args.append(st)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self._all(q, args)]

    # ------------------------------------------------------------------ 판정서 보관함(고객이 받는 것)
    def save_report(self, report_id: str, run_id: str, customer_id: str, shop_id: str, published_at: str, report: dict, signed_by: str,
                    audited_by: str = "") -> None:
        payload = self._json_param(report)
        if self.pg:
            sql = ("INSERT INTO reports(report_id, run_id, customer_id, shop_id, published_at, report, signed_by, audited_by) "
                   "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT (report_id) DO UPDATE SET "
                   "run_id=EXCLUDED.run_id, customer_id=EXCLUDED.customer_id, shop_id=EXCLUDED.shop_id, "
                   "published_at=EXCLUDED.published_at, report=EXCLUDED.report, signed_by=EXCLUDED.signed_by, audited_by=EXCLUDED.audited_by")
        else:
            sql = "INSERT OR REPLACE INTO reports VALUES(?,?,?,?,?,?,?,?)"
        self._exec(sql, (report_id, run_id, customer_id, shop_id, published_at, payload, signed_by, audited_by))

    def reports(self, customer_id: str | None = None) -> list[dict]:
        q, args = ("SELECT * FROM reports WHERE customer_id=? ORDER BY published_at DESC", (customer_id,)) if customer_id else \
            ("SELECT * FROM reports ORDER BY published_at DESC", ())
        return [dict(r) | {"report": _json_value(r["report"], {})} for r in self._all(q, args)]

    def report_for(self, run_id: str) -> dict | None:
        r = self._all("SELECT * FROM reports WHERE run_id=?", (run_id,))
        return dict(r[0]) | {"report": _json_value(r[0]["report"], {})} if r else None

    # ------------------------------------------------------------------ 결제 조회(commerce 원장 — 환불 연결용)
    def payment_of(self, run_id: str) -> str:
        from ..mcp.ledger_store import commerce_store
        pay = commerce_store().first("payments", "run_id", run_id)
        return pay["payment_id"] if pay else ""

    # ------------------------------------------------------------------ 개인정보 제3자 제공 내역
    def add_sharing(self, run_id: str, customer_id: str, partner: str, provider: str, purpose: str, fields: list[str], status: str) -> None:
        self._exec("INSERT INTO sharing(run_id, customer_id, partner, provider, purpose, fields, status, ts) VALUES(?,?,?,?,?,?,?,?)",
                   (run_id, customer_id, partner, provider, purpose, self._json_param(fields), status, time.time()))

    def sharing(self, customer_id: str | None = None) -> list[dict]:
        q, args = ("SELECT * FROM sharing WHERE customer_id=? ORDER BY ts DESC", (customer_id,)) if customer_id else \
            ("SELECT * FROM sharing ORDER BY ts DESC", ())
        return [dict(r) | {"fields": _json_value(r["fields"], [])} for r in self._all(q, args)]

    # ------------------------------------------------------------------ 상담 연결 티켓
    def add_ticket(self, customer_id: str, topic: str, transcript: list[dict]) -> int:
        payload = self._json_param(transcript)
        if self.pg:
            def go():
                try:
                    row = self.conn.execute(
                        "INSERT INTO tickets(customer_id, topic, transcript, status, memo, handled_by, ts) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                        (customer_id, topic, payload, "open", "", "", time.time())).fetchone()
                    self.conn.commit()
                    return int(row["id"])
                except Exception:
                    self._rollback()
                    raise
            with self.lock:
                return self._retry(go)
        with self.lock:
            cur = self.conn.execute("INSERT INTO tickets(customer_id, topic, transcript, status, memo, handled_by, ts) VALUES(?,?,?,?,?,?,?)",
                                    (customer_id, topic, payload, "open", "", "", time.time()))
            self.conn.commit()
            return cur.lastrowid

    def tickets(self, status: str | None = None) -> list[dict]:
        q, args = ("SELECT * FROM tickets WHERE status=? ORDER BY ts DESC", (status,)) if status else ("SELECT * FROM tickets ORDER BY ts DESC", ())
        return [dict(r) | {"transcript": _json_value(r["transcript"], [])} for r in self._all(q, args)]

    def close_ticket(self, tid: int, memo: str, by: str) -> None:
        self._exec("UPDATE tickets SET status='closed', memo=?, handled_by=? WHERE id=?", (memo[:300], by, tid))

    # ------------------------------------------------------------------ 피드백 (Day085)
    def add_feedback(self, run_id: str, customer_id: str, user: str, kind: str, score: float, comment: str = "") -> None:
        user_col = '"user"' if self.pg else "user"
        self._exec(f"INSERT INTO feedback(run_id, customer_id, {user_col}, kind, score, comment, ts) VALUES(?,?,?,?,?,?,?)",
                   (run_id, customer_id, user, kind, score, comment[:300], time.time()))

    def feedback(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM feedback ORDER BY ts DESC")]

    def feedback_summary(self) -> dict:
        rows = self.feedback()
        thumbs = [r for r in rows if r["kind"] == "thumbs"]
        return {"count": len(thumbs), "positive": round(sum(r["score"] for r in thumbs) / len(thumbs), 3) if thumbs else None,
                "rejects": sum(1 for r in rows if r["kind"] == "reject"), "comments": [r for r in rows if r["comment"]][:10]}

    # ------------------------------------------------------------------ 작업 큐 멱등성
    def job_done(self, key: str) -> str | None:
        r = self._all("SELECT run_id FROM jobs WHERE job_key=?", (key,))
        return r[0]["run_id"] if r else None

    def clear_jobs(self, prefix: str) -> None:
        """그날 밤사이 주문의 처리 기록을 지운다(시연 초기화 — 같은 주문을 다시 처리할 수 있게)."""
        self._exec("DELETE FROM jobs WHERE job_key LIKE ?", (prefix + "%",))

    def mark_job(self, key: str, run_id: str) -> None:
        if self.pg:
            self._exec("INSERT INTO jobs(job_key, run_id, ts) VALUES(?,?,?) ON CONFLICT (job_key) DO UPDATE SET "
                       "run_id=EXCLUDED.run_id, ts=EXCLUDED.ts", (key, run_id, time.time()))
        else:
            self._exec("INSERT OR REPLACE INTO jobs VALUES(?,?,?)", (key, run_id, time.time()))
