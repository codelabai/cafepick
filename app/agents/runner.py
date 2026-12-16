"""실행기 — 분석 시작·재개(서명·품질감사)·조회·밤사이 주문 처리. (Day060 체크포인터, Day061 HITL, Day017 OBO, Day090 Batch)

- 시작: 요청자 토큰(고객 본인·분석 작업자)을 인가 서버에서 '에이전트 위임 토큰'으로 교환(OBO)해 메모리에만 두고 그래프를 돌린다.
  결제는 주문 시점에 이미 끝나 있고(approval:order), 그래프 안에서 새 결제는 일어나지 않는다
- 재개: 단계마다 권한을 확인한다
    · 컨설턴트 서명: 그 권역의 담당 창업 컨설턴트(report:sign)만 — 다른 권역 컨설턴트는 403
    · 품질감사: 품질감사(audit:approve)만
  서명·반려를 결정하는 순간에만 발행 승인 토큰(발행+환불, 60초)을 받아 다음 노드에 넘긴다.
  컨설턴트가 반려하면 환불 saga 가 결제 대금을 자동으로 돌려준다(약관 제2조)
- 체크포인터: SqliteSaver(파일). 서버가 재시작돼도 서명 대기 분석이 그대로 남는다
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import sqlite3
import time
import uuid

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from ..config import settings
from ..domain import Principal, can_sign, can_view_run, consultant_of, customers, districts, shops
from ..ops import tracing
from ..ops.ledger import LEDGER
from ..security.aserver import AGENT_SCOPES
from ..security.tokens import exchange
from . import report as vf
from .store import Store

STORE = Store()
CHECKPOINT_DB = settings.state_dir / "checkpoints.sqlite"
_conn = sqlite3.connect(CHECKPOINT_DB, check_same_thread=False)
GRAPH = vf.build(SqliteSaver(_conn))


class RunError(Exception):
    def __init__(self, status: int, desc: str):
        super().__init__(desc)
        self.status, self.desc = status, desc


def _cfg(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}}


def pending(run_id: str) -> dict | None:
    snap = GRAPH.get_state(_cfg(run_id))
    for t in snap.tasks:
        if t.interrupts:
            return t.interrupts[0].value
    return None


def _finish(run_id: str, t0: float) -> None:
    p = pending(run_id)
    row = STORE.get(run_id) or {}
    STORE.update(run_id, ms=round(row.get("ms", 0) + (time.perf_counter() - t0) * 1000, 1))
    if p:
        tracing.mark_open(run_id)
    else:
        st = GRAPH.get_state(_cfg(run_id)).values.get("status", "")
        tracing.end_trace(run_id, "ok" if st in ("published", "refunded", "reject_failed") else "error", outcome=st,
                          cost_usd=LEDGER.run_cost(run_id))


def _drive(inp, run_id: str, progress=None) -> None:
    """그래프를 노드 단위로 진행시키며 진행 상황을 알린다(SSE·화면 진행 표시용, Day008 스트리밍)."""
    for upd in GRAPH.stream(inp, _cfg(run_id), stream_mode="updates"):
        if progress:
            for name in upd:
                if not name.startswith("__"):
                    progress(name)


def start(customer_id: str, shop_id: str, requester: Principal, subject_token: str, consents: list[str] | None = None,
          mode: str = "on_demand", concept: str = "", payment_id: str = "", run_id: str | None = None, progress=None) -> dict:
    if customer_id not in customers():
        raise RunError(404, "없는 고객")
    sh = shops().get(shop_id)
    if not sh:
        raise RunError(404, "없는 점포")
    if not sh["survey"]:
        raise RunError(409, "실사 보고서가 등록되지 않아 분석할 수 없습니다 — 실사 등록 후 다시 주문하세요(분석 기준 제9조)")
    if not (requester.role in ("service", "ops") or (requester.role == "customer" and requester.customer_id == customer_id)):
        raise RunError(403, "본인 주문만 요청할 수 있습니다")
    consents = sorted(set(consents or []) & {"loan", "franchise"})
    run_id = run_id or f"RP-{settings.today.strftime('%m%d')}-{shop_id[3:]}-{uuid.uuid4().hex[:4].upper()}"
    vf.AGENT_TOKENS[run_id] = exchange(subject_token, " ".join(sorted(AGENT_SCOPES)),
                                       consent=consents if requester.role in ("customer", "service") else None)
    STORE.create(run_id, customer_id, shop_id, consultant_of(shop_id), mode, requester.username)
    tracing.start_trace(run_id, "report", customer=customer_id, shop_id=shop_id, mode=mode, requested_by=requester.username)
    t0 = time.perf_counter()
    try:
        _drive({"run_id": run_id, "customer_id": customer_id, "shop_id": shop_id, "concept": concept,
                "requested_by": requester.username, "mode": mode, "as_of": settings.today.isoformat(), "payment_id": payment_id,
                "consents": consents if requester.role in ("customer", "service") else []},
               run_id, progress)
    except Exception as e:
        STORE.update(run_id, status="failed")
        STORE.append_log(run_id, {"stage": "error", "text": f"{type(e).__name__}: {e}"[:200]})
        tracing.end_trace(run_id, "error", error=str(e)[:200])
        raise
    finally:
        vf.AGENT_TOKENS.pop(run_id, None)
    _finish(run_id, t0)
    return view(run_id)


ACTIONS = {"consultant": {"approve", "edit", "revise", "reject"}, "audit": {"approve", "reject"}}


def resume(run_id: str, decision: dict, approver: Principal, subject_token: str, progress=None) -> dict:
    row = STORE.get(run_id)
    if not row:
        raise RunError(404, "없는 실행")
    if row["status"] in CLOSED:
        raise RunError(409, f"{row['status_label']} 상태의 실행은 결정할 수 없습니다")
    p = pending(run_id)
    if not p:
        raise RunError(409, "결정 대기 중인 실행이 아닙니다")
    stage, action = p["stage"], decision.get("action")
    if action not in ACTIONS[stage]:
        raise RunError(400, f"{stage} 단계에서 할 수 없는 동작: {action}")
    if stage == "consultant" and not (can_sign(approver, row["shop_id"]) and "report:sign" in approver.scope):
        zone = districts().get(shops()[row["shop_id"]]["district"], {}).get("zone", "")
        raise RunError(403, f"{row['shop_id']} 은(는) {zone} 권역 점포입니다 — 담당 창업 컨설턴트만 서명할 수 있습니다")
    if stage == "audit" and not (approver.role == "auditor" and "audit:approve" in approver.scope):
        raise RunError(403, "품질감사만 2차 확인할 수 있습니다")
    vals = GRAPH.get_state(_cfg(run_id)).values
    # 서명이든 반려든 최종 결정 순간에만 발행 승인 토큰(발행+환불, 60초)을 받는다 — 반려는 환불 saga 의 근거가 된다
    if (stage == "consultant" and action in ("approve", "reject") and not (action == "approve" and vals.get("needs_audit"))) or             (stage == "audit" and action in ("approve", "reject")):
        vf.APPROVAL_TOKENS[run_id] = exchange(subject_token, "commerce:publish commerce:refund",
                                              approval={"run_id": run_id, "report_hash": vals["report_hash"]})
    if action in ("edit", "revise"):
        vf.AGENT_TOKENS[run_id] = exchange(subject_token, " ".join(sorted(AGENT_SCOPES)))
    if tracing.TRACES.get(run_id) is None:
        tracing.load(run_id)
    with tracing.bind(run_id):
        tracing.event(f"human:{stage}:{action}", "human", by=approver.username, comment=decision.get("comment", "")[:80])
    STORE.append_log(run_id, {"stage": stage, "action": action, "by": approver.username, "comment": decision.get("comment", "")})
    t0 = time.perf_counter()
    try:
        _drive(Command(resume=decision | {"by": approver.username}), run_id, progress)
    finally:
        vf.AGENT_TOKENS.pop(run_id, None)
        vf.APPROVAL_TOKENS.pop(run_id, None)
    _finish(run_id, t0)
    return view(run_id)


def view(run_id: str) -> dict:
    row = STORE.get(run_id)
    if not row:
        raise RunError(404, "없는 실행")
    vals = GRAPH.get_state(_cfg(run_id)).values
    tin, tout = LEDGER.run_tokens(run_id)
    quotes = {k: {x: y for x, y in q.items() if x != "card"} for k, q in (vals.get("quotes") or {}).items()}
    return row | {"pending": pending(run_id), "draft": vals.get("draft"), "refs": vals.get("refs", {}), "issues": vals.get("issues", []),
                  "history": vals.get("history", []), "plan": vals.get("plan", []), "profile": vals.get("profile", {}),
                  "shop": vals.get("shop", {}), "verdict": vals.get("verdict", {}), "facts": vals.get("facts", {}),
                  "survey": vals.get("survey", {}), "simulation": vals.get("simulation", {}), "district_info": vals.get("district", {}),
                  "quotes": quotes, "consents": vals.get("consents", []), "refund": vals.get("refund"),
                  "tainted": vals.get("tainted", False), "result": vals.get("result"),
                  "cost_usd": LEDGER.run_cost(run_id), "tokens": {"in": tin, "out": tout}}


CLOSED = ("archived", "expired")          # 결정·발행이 더는 일어나지 않는 상태(보관·기한 만료 — 결제는 환불됨)
UNFINISHED = ("running", "paid", "pending_consultant", "pending_audit")


def today_prefix() -> str:
    """오늘 판 실행 ID 의 머리(RP-MMDD-). 실행 ID 는 기준일로 만든다 — CF_TODAY 로 기준일을 고정해도 그날 실행만 고른다."""
    return f"RP-{settings.today.strftime('%m%d')}-"


def today_runs(status: str | None = None) -> list[dict]:
    """오늘 판 실행(보관 제외). 체크포인트는 날마다 새 파일이라 지난 날 실행은 서명·감사를 이어 갈 수 없다 — 화면은 오늘 판만 다룬다.
    MMDD 는 해가 바뀌면 겹치므로 최근 7일 안에 만든 것만 본다."""
    return STORE.list(status=status, run_prefix=today_prefix(), since=time.time() - 7 * 86400, exclude=("archived",))


def visible_runs(p: Principal, status: str | None = None) -> list[dict]:
    return [r for r in today_runs(status) if can_view_run(p, r)]


def order_key(r: dict) -> str:
    return f"{settings.today}:{r['customer_id']}:{r['shop_id']}"


def overnight_status() -> list[dict]:
    """오늘 처리할 밤사이 주문과 처리 결과(운영 콘솔 '밤사이 주문 처리' 카드)."""
    from ..domain import data
    out = []
    for r in data()["requests"]:
        rid = STORE.job_done(order_key(r))
        row = (STORE.get(rid) or {}) if rid else {}
        out.append({"customer_id": r["customer_id"], "customer": customers().get(r["customer_id"], {}).get("name", r["customer_id"]),
                    "shop_id": r["shop_id"], "consents": r.get("consents", []), "concept": r.get("concept", ""), "ordered_at": r.get("ordered_at", ""),
                    "run_id": rid, "status": row.get("status"), "status_label": row.get("status_label"), "verdict": row.get("verdict"),
                    "score": row.get("score"), "headline": row.get("headline")})
    return out


def archive_today(by: str) -> dict:
    """시연 초기화: 오늘 판 실행을 보관 처리한다. 발행 전 실행은 결제를 환불하고, 밤사이 주문 처리 기록을 지워 다시 처리할 수 있게 한다.
    발행된 리포트는 고객에게 이미 전달됐으므로 그대로 두고(보관 표시만), 원장 기록은 지우지 않는다."""
    from ..mcp.servers import commerce_state
    st = commerce_state()
    pays = {p["run_id"]: p for p in st["payments"] if not p["refunded"]}
    published = {r["run_id"] for r in st["published"]}
    out = {"archived": 0, "refunded": 0, "refunded_won": 0}
    for row in today_runs():
        rid = row["run_id"]
        pay = pays.get(rid)
        if pay and rid not in published:
            res = _refund_failed(rid, pay["payment_id"], f"시연 초기화({by})")
            if not res.get("error"):
                out["refunded"] += 1
                out["refunded_won"] += pay["amount"]
        STORE.update(rid, status="archived")
        STORE.append_log(rid, {"stage": "archive", "text": f"시연 초기화로 보관 — {by}"})
        out["archived"] += 1
    STORE.clear_jobs(f"{settings.today}:")
    return out


def process_requests(requester: Principal, subject_token: str) -> list[dict]:
    """밤사이 접수된 리포트 주문 처리(작업자). 같은 주문은 한 번만(job_key), 최대 3개 동시.
    결제는 전날 밤 온라인으로 이미 끝났다 — 작업자는 그 정산 내역을 오늘 원장에 옮겨 적고(prepaid) 분석만 시작한다."""
    from ..domain import data
    from ..mcp.servers import record_prepaid_payment
    todo = [r for r in data()["requests"] if not STORE.job_done(order_key(r))]

    def work(r):
        key = order_key(r)
        run_id = f"RP-{settings.today.strftime('%m%d')}-{r['shop_id'][3:]}-{uuid.uuid4().hex[:4].upper()}"
        payment_id = record_prepaid_payment(run_id, r["customer_id"], r["shop_id"], r.get("ordered_at", ""))
        base = {"customer_id": r["customer_id"], "shop_id": r["shop_id"], "run_id": run_id}
        try:
            v = start(r["customer_id"], r["shop_id"], requester, subject_token, r["consents"], "request",
                      r.get("concept", ""), payment_id, run_id)
        except Exception as e:
            # 분석이 못 가면 선결제를 바로 돌려주고(약관 제2조) 주문을 처리 완료로 적는다 — 재기동 때마다 같은 주문을
            # 다시 결제하던 문제(2026-12-16 라이브: 주문 3건 → 결제 6건 · 환불 0건). 고객은 다시 주문하면 된다
            reason = e.desc if isinstance(e, RunError) else f"{type(e).__name__}: {e}"
            _refund_failed(run_id, payment_id, reason)
            STORE.mark_job(key, run_id)
            return base | {"error": reason[:200]}
        STORE.mark_job(key, v["run_id"])
        return base | {"status": v["status"]}

    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        out = list(ex.map(work, todo))
    return sorted(out, key=lambda x: x["customer_id"])


def _refund_failed(run_id: str, payment_id: str, reason: str) -> dict:
    """분석이 끝나지 못한 주문의 결제 대금을 전액 환불한다(saga 보상). 같은 결제는 한 번만 환불된다(refund_payment 멱등)."""
    from ..mcp.servers import refund_payment
    res = refund_payment(payment_id, f"분석 미완료로 자동 환불: {reason}"[:200], run_id)
    STORE.append_log(run_id, {"stage": "refund", "text": "자동 환불 " + ("완료" if not res.get("error") else f"실패 — {res['error']}")})
    return res


STALE_RUNNING_S = 30 * 60


def reconcile_orphan_payments() -> list[dict]:
    """결제는 됐는데 분석이 끝나지 못한 주문(실패, 프로세스가 죽어 30분 넘게 '분석 중', 지난 날의 서명·감사 대기)을 찾아 환불한다.
    작업자가 기동할 때 한 번 돈다 — 옛 코드가 환불 없이 남긴 결제도 여기서 정리된다. 발행·환불·진행 중인 건은 건드리지 않는다."""
    from ..mcp.servers import commerce_state
    st = commerce_state()
    done = {r["run_id"] for r in st["published"]} | {r["run_id"] for r in st["refunds"]}
    fixed = []
    for pay in st["payments"]:
        if pay["refunded"] or pay["run_id"] in done:
            continue
        row = STORE.get(pay["run_id"])
        if not row:
            continue
        expired = row["status"] in UNFINISHED and not pay["run_id"].startswith(today_prefix())
        stale = not expired and row["status"] == "running" and time.time() - (row.get("updated_at") or 0) > STALE_RUNNING_S
        if row["status"] != "failed" and not stale and not expired:
            continue
        if expired:   # 체크포인트가 날마다 새 파일이라 지난 날 서명 대기는 이어 갈 수 없다 — 결제를 돌려준다
            STORE.update(pay["run_id"], status="expired")
            STORE.append_log(pay["run_id"], {"stage": "error", "text": "기준일이 지나 서명·감사를 이어 갈 수 없어 만료됨"})
        elif stale:
            STORE.update(pay["run_id"], status="failed")
            STORE.append_log(pay["run_id"], {"stage": "error", "text": "분석 중 서버가 재시작돼 중단됨"})
        res = _refund_failed(pay["run_id"], pay["payment_id"], "기한 만료" if expired else "분석 중단" if stale else "분석 실패")
        if not res.get("error"):
            fixed.append({"run_id": pay["run_id"], "payment_id": pay["payment_id"], "amount": pay["amount"]})
    return fixed
