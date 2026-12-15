"""PostgreSQL 원장 이식 — 파일 원장 읽기·이벤트 키·선택적 실DB 왕복.

실DB 주소는 CF_TEST_POSTGRES_URL로 줄 수 있다. 주소가 없으면 선택 설치된 pgserver로 임시 Postgres를
띄우고, 둘 다 없으면 실DB 테스트만 건너뛴다. 로컬 기본 테스트는 Postgres가 없어도 된다는 교육용 원칙을 유지한다.
"""
import json
import os
import uuid

import pytest

from app.agents.store import Store
from app.db import backend_info, canonical_event_key, connect_postgres, normalize_database_url
from app.mcp.ledger_store import JsonlCommerceStore, PostgresCommerceStore, event_parts
from app.migrate_postgres import migrate, read_source

PG_URL = os.environ.get("CF_TEST_POSTGRES_URL", "")


@pytest.fixture(scope="module")
def pg_url(tmp_path_factory):
    """실DB 주소를 준다. 환경변수가 없으면 선택 설치된 pgserver로 임시 Postgres를 띄운다."""
    if PG_URL:
        yield PG_URL
        return
    pgserver = pytest.importorskip("pgserver", reason="CF_TEST_POSTGRES_URL 또는 pgserver가 없으면 실제 Postgres 왕복은 건너뜀")
    pgdata = tmp_path_factory.mktemp("pgserver") / "data"
    server = pgserver.get_server(pgdata, cleanup_mode="delete")
    yield server.get_uri("postgres")
    server.cleanup()


def make_file_state(state):
    state.mkdir(parents=True)
    store = Store(path=state / "app.sqlite", database_url="")
    run_id = "RP-PGTEST-" + uuid.uuid4().hex[:8].upper()
    store.create(run_id, "C201", "SH-1001", "hong.cons", "request", "tester")
    store.update(run_id, status="pending_consultant", headline="테스트", verdict="조건부 추천", score=87, log=[{"stage": "judge"}])
    store.save_report("RPT-T-" + run_id[-8:], run_id, "C201", "SH-1001", "2027-06-22T10:00:00", {"headline": "테스트"}, "hong.cons")
    store.add_sharing(run_id, "C201", "daonbank", "다온은행", "대출 견적", ["credit_band"], "completed")
    tid = store.add_ticket("C201", "리포트 문의", [{"role": "user", "text": "질문"}])
    store.close_ticket(tid, "처리 완료", "lee.cs")
    store.add_feedback(run_id, "C201", "dojeon", "thumbs", 1.0, "좋아요")
    store.mark_job("job:" + run_id, run_id)
    pay = {"payment_id": "PAY-T-" + run_id[-8:], "run_id": run_id, "customer_id": "C201", "shop_id": "SH-1001",
           "amount": 49000, "at": "2027-06-22T09:00:00"}
    JsonlCommerceStore(state).append("payments", pay)
    return run_id


def test_event_key_and_parts_are_deterministic():
    rec = {"run_id": "RP-1", "payment_id": "PAY-1", "amount": 49000, "at": "2027-06-22T09:00:00"}
    assert canonical_event_key(rec) == canonical_event_key(dict(reversed(list(rec.items()))))
    part = event_parts("payments", rec)
    assert part["record_id"] == "PAY-1" and part["subject_id"] is None and part["recorded_at"] == rec["at"]
    refund = event_parts("refunds", {"refund_id": "RFD-1", "payment_id": "PAY-1", "run_id": "RP-1", "amount": 49000})
    assert refund["record_id"] == "RFD-1" and refund["subject_id"] == "PAY-1"
    published = event_parts("published", {"report_id": "RPT-1", "run_id": "RP-1", "published_at": "2027-06-22T10:00:00"})
    assert published["record_id"] == "RPT-1" and published["recorded_at"] == "2027-06-22T10:00:00"
    with pytest.raises(ValueError):
        event_parts("unknown", rec)


def test_backend_info_never_exposes_password():
    info = backend_info("postgresql://cafepick:secret-password@db.example:5432/cafepick")
    assert info["postgres"] and info["host"] == "db.example" and info["database"] == "cafepick"
    assert "secret-password" not in json.dumps(info)
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql://u:p@h/db"
    assert normalize_database_url("postgresql+psycopg://u:p@h/db") == "postgresql://u:p@h/db"


def test_read_source_extracts_sqlite_and_jsonl(tmp_path):
    state = tmp_path / "2027-06-22"
    run_id = make_file_state(state)
    src = read_source(state)
    assert [r["run_id"] for r in src["core"]["runs"]] == [run_id]
    assert src["core"]["reports"][0]["run_id"] == run_id and src["core"]["tickets"][0]["status"] == "closed"
    assert src["core"]["feedback"][0]["user"] == "dojeon"
    assert src["commerce"]["payments"][0]["run_id"] == run_id


def test_postgres_store_and_commerce_roundtrip(pg_url):
    suffix = uuid.uuid4().hex[:8].upper()
    run_id = "RP-PG-" + suffix
    store = Store(database_url=pg_url)
    store.create(run_id, "C201", "SH-1001", "hong.cons", "request", "pytest")
    store.update(run_id, status="pending_consultant", log=[{"stage": "judge", "text": "postgres"}])
    row = store.get(run_id)
    assert row["status"] == "pending_consultant" and row["log"][0]["stage"] == "judge"
    store.save_report("RPT-PG-" + suffix, run_id, "C201", "SH-1001", "2027-06-22T10:00:00", {"headline": "postgres"}, "hong.cons")
    assert store.report_for(run_id)["report"]["headline"] == "postgres"
    store.add_sharing(run_id, "C201", "daonbank", "다온은행", "대출 견적", ["credit_band"], "completed")
    assert store.sharing("C201")[0]["fields"] == ["credit_band"]
    tid = store.add_ticket("C201", "postgres", [{"role": "user", "text": "질문"}])
    store.close_ticket(tid, "완료", "lee.cs")
    assert next(t for t in store.tickets() if t["id"] == tid)["status"] == "closed"
    store.add_feedback(run_id, "C201", "dojeon", "thumbs", 1.0, "")
    store.mark_job("pg:" + run_id, run_id)
    assert store.job_done("pg:" + run_id) == run_id

    commerce = PostgresCommerceStore(pg_url)
    pay = {"payment_id": "PAY-PG-" + suffix, "run_id": run_id, "customer_id": "C201", "shop_id": "SH-1001",
           "amount": 49000, "at": "2027-06-22T09:00:00"}
    assert commerce.append("payments", pay) == pay
    assert commerce.first("payments", "run_id", run_id)["payment_id"] == pay["payment_id"]
    assert commerce.first("payments", "payment_id", pay["payment_id"])["run_id"] == run_id
    assert commerce.append("payments", pay)["duplicate"]
    retry = pay | {"at": "2027-06-22T09:00:01"}       # payload는 달라도 run_id 자연키가 같으면 멱등 재시도다
    assert commerce.append("payments", retry)["duplicate"]
    pub = {"report_id": "RPT-PG-" + suffix, "run_id": run_id, "customer_id": "C201", "shop_id": "SH-1001",
           "report_hash": "h", "title": "postgres", "published_at": "2027-06-22T10:00:00"}
    assert commerce.append("published", pub) == pub
    ref = {"payment_id": pay["payment_id"], "run_id": run_id, "amount": 49000, "reason": "테스트", "at": "2027-06-22T11:00:00",
           "refund_id": "RFD-PG-" + suffix}
    assert commerce.append("refunds", ref) == ref
    assert any(p["run_id"] == run_id for p in commerce.read("payments"))


def test_file_to_postgres_migration_is_repeatable(tmp_path, pg_url):
    state = tmp_path / "2027-06-22"
    run_id = make_file_state(state)
    first = migrate(state, pg_url)
    second = migrate(state, pg_url)
    assert first["inserted_commerce"]["payments"] == 1
    assert second["inserted_commerce"]["payments"] == 0       # 같은 payload는 event_key로 건너뛴다
    conn = connect_postgres(pg_url)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM runs WHERE run_id=%s", (run_id,)).fetchone()["n"] == 1
        assert conn.execute("SELECT COUNT(*) AS n FROM sharing WHERE run_id=%s", (run_id,)).fetchone()["n"] == 1
        assert conn.execute("SELECT COUNT(*) AS n FROM commerce_events WHERE run_id=%s AND kind='payments'", (run_id,)).fetchone()["n"] == 1
    finally:
        conn.close()


def test_postgres_backends_recover_after_server_drops_connections(pg_url):
    """Neon 이 유휴 컴퓨트를 멈추며 연결을 끊은 뒤에도 원장·commerce 원장이 다시 접속해야 한다.

    서버 쪽에서 연결을 강제로 끊으므로 pgserver 임시 서버에서만 돌린다(실제 DB 의 다른 세션을 끊지 않게)."""
    if PG_URL:
        pytest.skip("CF_TEST_POSTGRES_URL 실DB 에서는 다른 세션을 끊지 않는다")
    import psycopg
    store, commerce = Store(database_url=pg_url), PostgresCommerceStore(pg_url)
    run_id = "RP-DROP-" + uuid.uuid4().hex[:8].upper()
    store.create(run_id, "C201", "SH-1001", "hong.cons", "request", "pytest")
    with psycopg.connect(normalize_database_url(pg_url), autocommit=True) as c:
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND datname = current_database()")
    assert store.get(run_id)["run_id"] == run_id               # 예전에는 OperationalError 가 영구히 났다
    assert commerce.first("payments", "run_id", run_id) is None
    store.conn.close()
    commerce.conn.close()
