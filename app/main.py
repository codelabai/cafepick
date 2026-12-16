"""cafepick 카페 창업 상권 분석 플랫폼 리소스 API. (Day006~016 백엔드·인증, Day107 클라이언트 연동, Day111 운영)

실행: uvicorn app.main:app --port 8070   (인가 서버 :8071, 제휴사 A2A: 다온은행 :8072 · 모카빈 :8073)

scope 와 화면
  (공개)                         상권·점포 둘러보기 — 로그인 없이
  report:read                    내 리포트(고객) / 분석 라인 조회(임직원)
  report:order · chat:ask        심화 리포트 주문(결제·제휴 견적 동의 포함) · 문의 챗
  report:review · report:sign    분석 라인(서명 대기 · 검토 · 서명 · 수정 · 반려) — 담당 권역 창업 컨설턴트
  audit:approve                  품질감사 2차 확인
  consult:read · consult:write   상담 연결 큐 — 고객상담
  run:create · ops:read          운영: 분석 실행·작업 큐 / 운영 콘솔
  ops:admin · audit:read         장애 주입·전환 / 감사 로그 — 로그인 때 받지 않는 권한(step-up)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import threading
import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .config import ROOT, settings
from .domain import CLASS_LABEL, CLASS_RANK, ROLE_LABEL, Principal, can_view_run, consultant_of, customers, districts, shops
from .security.clients import client_for
from .security.ratelimit import TokenBucket
from .security.tokens import TokenError, verify

DEMO = os.getenv("DEMO_LOGIN", "1") != "0"     # 시연 모드 — 화면의 시연 계정 목록과 같은 스위치

log = logging.getLogger("cafepick")
logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
bucket = TokenBucket(settings.bucket_capacity, settings.bucket_refill_per_sec)


class State:
    ready = False
    boot_ms = 0.0
    last_jobs: str = ""
    jobs_result: list = []


state = State()


JOBS_LOCK = threading.Lock()      # 작업자 주기 실행과 운영 콘솔 버튼이 같은 주문을 동시에 처리하지 않게


def run_jobs_as_service() -> list:
    """밤사이 접수된 심화 리포트 주문을 분석 작업자(서비스 토큰, client_credentials)로 처리한다.
    운영 콘솔의 '밤사이 주문 처리' 버튼도 이 경로를 탄다 — 고객 동의(제휴 견적)는 작업자 토큰에만 실리므로 운영자 토큰으로 돌리면 견적이 빠진다."""
    from .agents import runner
    from .security.tokens import service_token
    with JOBS_LOCK:
        tok = service_token()
        p, _ = verify(tok)
        state.last_jobs = settings.today.isoformat()
        refunded = runner.reconcile_orphan_payments()          # 분석이 끝나지 못한 채 남은 결제를 먼저 환불한다
        if refunded:
            log.info(json.dumps({"event": "orphan_refunds", "runs": [r["run_id"] for r in refunded]}))
        state.jobs_result = runner.process_requests(p, tok)
        log.info(json.dumps({"event": "request_jobs", "runs": len(state.jobs_result)}))
        return state.jobs_result


async def worker_loop():
    while True:
        try:
            if state.last_jobs != settings.today.isoformat():
                await asyncio.to_thread(run_jobs_as_service)
        except Exception as e:  # 실패는 다음 주기에 다시 시도한다
            log.info(json.dumps({"event": "jobs_error", "error": str(e)[:200]}))
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    t = time.perf_counter()
    from .gateway.gateway import gateway
    from .lake.runtime import lake
    if settings.database_url:
        from .db import connect_postgres
        conn = await asyncio.to_thread(connect_postgres)
        conn.close()
    await asyncio.to_thread(lake)
    await asyncio.to_thread(gateway)
    state.ready, state.boot_ms = True, round((time.perf_counter() - t) * 1000)
    log.info(json.dumps({"event": "ready", "ms": state.boot_ms}))
    task = asyncio.create_task(worker_loop()) if settings.worker_on else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="cafepick 상권 분석 API", version="1.0.0", lifespan=lifespan,
              description="카페픽 카페 창업 상권 분석 멀티에이전트 플랫폼 API (교육용 가상 데이터)")


@app.middleware("http")
async def access_log(request: Request, call_next):
    rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
    t = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = rid
    log.info(json.dumps({"event": "http", "rid": rid, "method": request.method, "path": request.url.path,
                         "status": response.status_code, "ms": round((time.perf_counter() - t) * 1000, 1)}))
    return response


# ---------------------------------------------------------------- 인가
PRM_PATH = "/.well-known/oauth-protected-resource"
SCOPES = ["report:read", "report:order", "chat:ask", "report:review", "report:sign", "audit:approve", "consult:read",
          "consult:write", "run:create", "ops:read", "lake:read", "ops:admin", "audit:read"]
bearer = HTTPBearer(auto_error=False)


def oauth_challenge(e: TokenError, prm_url: str) -> HTTPException:
    parts = [f'resource_metadata="{prm_url}"', f'error="{e.error}"']
    if e.status == 403 and e.scope:
        parts.append(f'scope="{e.scope}"')
    return HTTPException(e.status, {"error": e.error, "error_description": e.desc, "scope": e.scope or None},
                         headers={"WWW-Authenticate": "Bearer " + ", ".join(parts)})


class Caller:
    def __init__(self, p: Principal, token: str):
        self.p, self.token = p, token


def require(*scopes: str):
    def dep(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Caller:
        prm_url = str(request.base_url).rstrip("/") + PRM_PATH
        if cred is None:
            raise oauth_challenge(TokenError("invalid_token", "Bearer 토큰이 필요합니다"), prm_url)
        try:
            p, claims = verify(cred.credentials, set(scopes))
            if p.role != "service" and claims.get("client_id") != client_for(p.role):   # 고객 앱 토큰으로 임직원 API 를 못 쓴다(그 반대도)
                raise TokenError("invalid_token", "이 로그인 창용으로 발급된 토큰이 아닙니다(client 불일치)")
        except TokenError as e:
            raise oauth_challenge(e, prm_url) from e
        if not bucket.allow(p.username):
            wait = max(1, round(bucket.retry_after(p.username)))
            raise HTTPException(429, "요청이 너무 많습니다. 잠시 후 다시 시도하세요", headers={"Retry-After": str(wait)})
        return Caller(p, cred.credentials)
    return dep


def _run_error(e) -> HTTPException:
    return HTTPException(e.status, e.desc)


def _customer(c: Caller) -> str:
    if c.p.role != "customer":
        raise HTTPException(403, "고객 전용")
    return c.p.customer_id


# ---------------------------------------------------------------- 공개
def _boot_build() -> str:
    try:
        from .buildsig import code_hash
        return code_hash()
    except Exception:
        return ""


# 기동 시점의 코드 해시 — 요청마다 계산하면 푸시 뒤 옛 프로세스도 디스크의 새 해시를 보고해 화면이 좀비 서버를 채택한다(2026-12-16)
BUILD = _boot_build()


@app.get("/health")
def health():
    from .agents.llm import LLM
    from .backends import health_persistence
    return {"status": "ok" if state.ready else "starting", "build": BUILD, "build_at": "boot", "model": LLM.name, "today": settings.today.isoformat(),
            "boot_ms": state.boot_ms, "worker": "on" if settings.worker_on else "off",
            "persistence": health_persistence()}


@app.get(PRM_PATH)
def prm():
    return {"resource": settings.resource_uri, "authorization_servers": [settings.as_url], "scopes_supported": SCOPES,
            "bearer_methods_supported": ["header"], "resource_name": "cafepick 상권 분석 API"}


@app.get("/public/overview")
def public_overview():
    """랜딩 화면용 공개 지표: 서비스 규모와 품질 게이트 결과(내용 없음)."""
    rep = _report()
    return {"today": settings.today.isoformat(), "districts": len(districts()), "shops": len(shops()),
            "surveyed": sum(1 for v in shops().values() if v.get("survey")), "price_won": settings.report_price_won,
            "gate": rep.get("release", {}).get("release"), "golden": rep.get("golden", {}).get("pass_rate"), "agents": 8, "mcp_servers": 7,
            "partners": 2}


def _shop_card(v: dict) -> dict:
    d = districts().get(v["district"], {})
    return {k: v[k] for k in ("id", "district", "floor", "pyeong", "deposit", "rent", "keymoney", "current_use", "interior",
                              "visibility", "parking", "listed_at", "agent", "concept_fit", "certified", "seller_type", "survey")} | {
        "district_name": d.get("name", ""), "zone": d.get("zone", ""), "density": d.get("density", ""), "trend": d.get("trend", "")}


@app.get("/districts")
def district_list():
    """상권 탐색(공개). 유동·밀도·트렌드 요약 — 상세 통계는 점포 실사와 함께 리포트에서."""
    out = []
    for did, d in sorted(districts().items()):
        n = sum(1 for v in shops().values() if v["district"] == did)
        out.append({"id": did, "name": d["name"], "type": d["type"], "zone": d["zone"], "weekday_flow": d["weekday_flow"],
                    "weekend_flow": d["weekend_flow"], "peak": d["peak"], "main_segment": d["main_segment"], "density": d["density"],
                    "trend": d["trend"], "cafe_count": d["cafe_count"], "vacancy_pct": d["vacancy_pct"], "rent_per_pyeong": d["rent_per_pyeong"],
                    "shops": n})
    return {"items": out}


@app.get("/districts/{did}")
def district_detail(did: str):
    d = districts().get(did)
    if not d:
        raise HTTPException(404, "없는 상권")
    return {k: d[k] for k in ("id", "name", "type", "zone", "weekday_flow", "weekend_flow", "peak", "main_segment", "rent_per_pyeong",
                              "vacancy_pct", "cafe_count", "density", "trend")} | {
        "shops": [_shop_card(v) for v in shops().values() if v["district"] == did]}


@app.get("/shops")
def shop_list(district: str = "", concept: str = "", max_rent: int = 0):
    """판매 중 점포(공개). 중개사 설명은 목록에 싣지 않는다(상세에서 '중개사 주장'으로)."""
    rows = [_shop_card(v) for v in shops().values()
            if (not district or district in (v["district"], districts().get(v["district"], {}).get("name", "")))
            and (not concept or concept == v["concept_fit"])]
    return {"items": [r for r in rows if not max_rent or r["rent"] <= max_rent]}


@app.get("/shops/{shop_id}")
def shop_detail(shop_id: str):
    from .mcp.servers import get_survey
    v = shops().get(shop_id)
    if not v:
        raise HTTPException(404, "없는 점포")
    sv = get_survey(shop_id)
    return _shop_card(v) | {"description": v["description"],
                            "survey_summary": {k: sv.get(k) for k in ("exists", "surveyed_at", "review_pages")}}


# ---------------------------------------------------------------- 회원가입(공개) — 인가 서버로 전달
class SignupIn(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=r"^[a-z0-9._-]+$")
    password: str = Field(min_length=4, max_length=100)
    name: str = Field(min_length=2, max_length=20)
    budget: int = Field(20000, ge=1000, le=200000)
    concept: str = "테이크아웃"
    hope_zones: list[str] = Field(default_factory=list)


@app.post("/signup")
def signup(body: SignupIn):
    """고객 회원가입 — 인가 서버가 계정을 만들고 초기 창업 프로필을 붙인다. 비밀번호는 해시만 보관."""
    try:
        r = httpx.post(f"{settings.as_url}/register", data=body.model_dump() | {"hope_zones": json.dumps(body.hope_zones, ensure_ascii=False)},
                       timeout=5)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"인가 서버 연결 실패: {e}") from e
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json().get("detail", r.text[:200]))
    return r.json()


# ---------------------------------------------------------------- 공통
@app.get("/me")
def me(c: Caller = Depends(require("report:read"))):
    from .security.aserver import user_rec
    p = c.p
    u = user_rec(p.username)
    out = {"username": p.username, "name": p.name, "role": p.role, "role_label": ROLE_LABEL.get(p.role, p.role), "title": u.get("title", ""),
           "scope": sorted(p.scope), "max_class": p.max_class, "class_label": CLASS_LABEL[p.max_class], "today": settings.today.isoformat()}
    if p.role == "customer":
        cu = customers().get(p.customer_id) or {}
        out |= {"customer_id": p.customer_id} | {k: cu.get(k) for k in ("credit_band", "budget", "cafe_exp", "hope_zones", "loan_plan",
                                                                       "concept", "channel", "wishlist")}
    if p.role == "consultant":
        from .domain import data, zone_consultant
        out["zones"] = sorted(z for z in data()["manifest"]["zones"] if zone_consultant(z) == p.username)
    return out


# ---------------------------------------------------------------- 고객
@app.get("/my/runs")
def my_runs(c: Caller = Depends(require("report:read"))):
    from .agents.runner import STORE
    return {"runs": STORE.list(customer_id=_customer(c))}


@app.get("/my/reports")
def my_reports(c: Caller = Depends(require("report:read"))):
    from .agents.runner import STORE, pending
    out = []
    for r in STORE.reports(_customer(c)):
        run = STORE.get(r["run_id"]) or {}
        out.append(r | {"status": run.get("status"), "status_label": run.get("status_label"), "awaiting": bool(pending(r["run_id"])),
                        "signed_by": _user_name(r.get("signed_by") or ""), "audited_by": _user_name(r.get("audited_by") or "")})
    return {"reports": out}


@app.get("/my/sharing")
def my_sharing(c: Caller = Depends(require("report:read"))):
    """개인정보 제3자 제공 내역: 언제 어느 제휴사에 어떤 항목이 나갔는지(값은 남기지 않는다)."""
    from .agents.runner import STORE
    return {"items": STORE.sharing(_customer(c))}


@app.get("/my/payments")
def my_payments(c: Caller = Depends(require("report:read"))):
    """내 결제·환불 내역(약관 제2조의 증거)."""
    from .mcp.servers import _read
    cid = _customer(c)
    pays = [p for p in _read("payments") if p["customer_id"] == cid]
    refs = {r["payment_id"]: r for r in _read("refunds")}
    return {"items": [p | {"refund": refs.get(p["payment_id"])} for p in pays]}


class OrderIn(BaseModel):
    shop_id: str = Field(pattern=r"^SH-\d{4}$")
    concept: str = Field("", max_length=20)
    consents: list[str] = Field(default_factory=list)
    agree: bool = False                    # 심화 리포트 이용 약관(환불 조건) 동의 — 체크하지 않으면 주문할 수 없다


def _order(c: Caller, body: OrderIn, progress=None) -> dict:
    """주문 = 결제(charge_order, 승인 토큰에 금액·점포·고객 바인딩) + 분석 시작. 결제만 되고 분석이 못 가는 일은 없다."""
    from .agents import runner
    from .gateway.gateway import gateway
    from .security.tokens import exchange
    if not body.agree:
        raise HTTPException(400, "심화 리포트 이용 약관(분석 반려·발행 실패 시 전액 환불, 발행 후 환불 불가)에 동의해 주세요")
    cid = _customer(c)
    sh = shops().get(body.shop_id)
    if not sh:
        raise HTTPException(404, "없는 점포")
    if not sh.get("survey"):
        raise HTTPException(400, "실사 보고서가 등록되지 않아 분석할 수 없습니다 — 실사 등록 후 다시 주문하세요(분석 기준 제9조)")
    run_id = f"RP-{settings.today.strftime('%m%d')}-{body.shop_id[3:]}-{uuid.uuid4().hex[:4].upper()}"
    tok = exchange(c.token, "commerce:order commerce:refund",
                   approval={"run_id": run_id, "shop_id": body.shop_id, "amount": settings.report_price_won})
    pay = gateway().call(tok, "commerce.charge_order", {"run_id": run_id, "customer_id": cid, "shop_id": body.shop_id,
                                                        "amount": settings.report_price_won}, run_id=run_id)
    if pay.get("error"):
        raise HTTPException(402, f"결제 실패: {pay.get('message', pay['error'])}")
    try:
        v = runner.start(cid, body.shop_id, c.p, c.token, body.consents, concept=body.concept, payment_id=pay["payment_id"],
                         run_id=run_id, progress=progress)
    except Exception as e:      # RunError 뿐 아니라 그래프 안의 예외(비활성 Tool·외부 장애)도 결제를 돌려준다
        gateway().call(tok, "commerce.refund_payment", {"run_id": run_id, "payment_id": pay["payment_id"],
                                                        "reason": f"분석 시작 실패로 자동 환불: {e}"[:200]}, run_id=run_id)
        if isinstance(e, runner.RunError):
            raise _run_error(e) from e
        log.info(json.dumps({"event": "order_failed", "run_id": run_id, "error": f"{type(e).__name__}: {e}"[:200]}))
        raise HTTPException(502, "분석을 시작하지 못해 결제 대금을 전액 환불했습니다 — 잠시 후 다시 주문해 주세요") from e
    return v | {"payment": {"payment_id": pay["payment_id"], "amount": pay["amount"]}}


@app.post("/orders")
def order(body: OrderIn, c: Caller = Depends(require("report:order"))):
    return _order(c, body)


@app.post("/orders/stream")
def order_stream(body: OrderIn, c: Caller = Depends(require("report:order"))):
    """SSE: 에이전트 노드가 끝날 때마다 진행 이벤트, 마지막에 결과 요약. (Day008)"""
    q: queue.Queue = queue.Queue()

    def work():
        try:
            v = _order(c, body, progress=lambda n: q.put({"event": "node", "node": n}))
            q.put({"event": "done", "run_id": v["run_id"], "status": v["status"], "verdict": (v.get("verdict") or {}).get("label")})
        except Exception as e:
            detail = getattr(e, "detail", getattr(e, "desc", str(e)))
            q.put({"event": "error", "error": str(detail)[:200]})
        q.put(None)

    threading.Thread(target=work, daemon=True).start()

    def events():
        while (item := q.get()) is not None:
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/orders/{run_id}/cancel")
def cancel_order(run_id: str, c: Caller = Depends(require("report:order"))):
    """발행 전 주문 취소 — 결제 취소(또는 환불)하고 분석을 멈춘다. 발행 후에는 취소할 수 없다(약관 제2조)."""
    from .agents.runner import STORE
    from .gateway.gateway import GatewayError, gateway
    from .mcp.servers import _first
    from .security.tokens import exchange
    cid = _customer(c)
    row = STORE.get(run_id)
    if not row or row["customer_id"] != cid:
        raise HTTPException(404, "내 주문이 아닙니다")
    if row["status"] == "published":
        raise HTTPException(409, "이미 발행된 리포트는 취소·환불되지 않습니다(약관 제2조)")
    pay = _first("payments", "run_id", run_id)
    if not pay:
        raise HTTPException(404, "결제 내역이 없습니다")
    tok = exchange(c.token, "commerce:order commerce:refund",
                   approval={"run_id": run_id, "shop_id": row["shop_id"], "amount": pay["amount"]})
    try:
        cancel = gateway().call(tok, "commerce.cancel_order", {"run_id": run_id, "reason": "고객 주문 취소(발행 전)"}, run_id=run_id)
        if cancel.get("error"):
            raise HTTPException(409, cancel.get("message") or "이미 발행된 리포트는 취소할 수 없습니다(약관 제2조)")
        ref = gateway().call(tok, "commerce.refund_payment", {"payment_id": pay["payment_id"], "reason": "고객 주문 취소(발행 전)",
                                                              "run_id": run_id}, run_id=run_id)
        if ref.get("error"):
            status = 409 if ref["error"] == "already_published" else 502
            raise HTTPException(status, ref.get("message") or f"환불 실패: {ref['error']}")
    except GatewayError as e:
        raise HTTPException(403, e.desc) from e
    STORE.update(run_id, status="refunded")
    STORE.append_log(run_id, {"stage": "cancel", "action": "cancel", "by": c.p.username, "comment": "고객 주문 취소"})
    return {"cancelled": True, "refund": ref}


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=300)


@app.post("/chat")
def chat(body: AskIn, c: Caller = Depends(require("chat:ask"))):
    from .agents.runner import STORE
    from .chat.service import ask
    return ask(body.question, c.p, STORE.reports(c.p.customer_id) if c.p.role == "customer" else [])


class FeedbackIn(BaseModel):
    run_id: str
    score: float = Field(ge=0, le=1)
    comment: str = Field("", max_length=300)


@app.post("/feedback")
def feedback(body: FeedbackIn, c: Caller = Depends(require("report:read"))):
    from .agents.runner import STORE
    if c.p.role != "customer" or not any(r["run_id"] == body.run_id for r in STORE.reports(c.p.customer_id)):
        raise HTTPException(404, "내 리포트가 아닙니다")
    STORE.add_feedback(body.run_id, c.p.customer_id, c.p.username, "thumbs", body.score, body.comment)
    return {"ok": True}


# ---------------------------------------------------------------- 임직원: 분석 라인
def _visible_run(run_id: str, p: Principal) -> dict:
    from .agents.runner import STORE
    row = STORE.get(run_id)
    if not row or not can_view_run(p, row):
        raise HTTPException(404, "없는 실행")       # 남의 권역·남의 고객 실행은 '없음'과 같은 응답
    return row


def _names(rows: list[dict]) -> list[dict]:
    names = {cid: cu["name"] for cid, cu in customers().items()}
    out = []
    for r in rows:
        d = districts().get(shops().get(r["shop_id"], {}).get("district", ""), {})   # 점포 원장에는 상권 '코드'만 있다 — 이름은 상권 원장에서
        out.append(r | {"customer": names.get(r["customer_id"], ""), "district_name": d.get("name", ""), "zone": d.get("zone", ""),
                        "consultant_name": _user_name(r.get("consultant") or "")})
    return out


@app.get("/runs")
def runs(status: str = "", c: Caller = Depends(require("report:read"))):
    from .agents import runner
    if c.p.role == "customer":
        raise HTTPException(403, "임직원 전용")
    return {"runs": _names(runner.visible_runs(c.p, status or None))}


@app.get("/runs/{run_id}")
def run_view(run_id: str, c: Caller = Depends(require("report:read"))):
    from .agents import runner
    _visible_run(run_id, c.p)
    v = runner.view(run_id)
    return v | {"customer": customers().get(v["customer_id"], {}).get("name", v["customer_id"]), "consultant_name": _user_name(v["consultant"])}


def _user_name(u: str) -> str:
    from .security.aserver import user_rec
    return user_rec(u).get("name") or u


@app.get("/runs/{run_id}/trace")
def run_trace(run_id: str, c: Caller = Depends(require("report:read"))):
    from .ops import tracing
    _visible_run(run_id, c.p)
    return {"run_id": run_id, "tree": tracing.tree(run_id)}


class DecisionIn(BaseModel):
    action: str = Field(pattern="^(approve|edit|revise|reject)$")
    comment: str = Field("", max_length=300)
    edits: dict | None = None


@app.post("/runs/{run_id}/decision")
def decide(run_id: str, body: DecisionIn, c: Caller = Depends(require("report:review"))):
    from .agents import runner
    _visible_run(run_id, c.p)
    try:
        return runner.resume(run_id, body.model_dump(exclude_none=True), c.p, c.token)
    except runner.RunError as e:
        raise _run_error(e) from e


class RunIn(BaseModel):
    customer_id: str
    shop_id: str
    concept: str = ""


@app.post("/runs")
def create_run(body: RunIn, c: Caller = Depends(require("run:create"))):
    """운영 점검용 분석 실행(결제 없이 — 제휴 견적 동의도 실을 수 없다. 고객 본인·작업자만 동의를 실을 수 있다)."""
    from .agents import runner
    try:
        return runner.start(body.customer_id, body.shop_id, c.p, c.token, concept=body.concept)
    except runner.RunError as e:
        raise _run_error(e) from e


@app.post("/jobs/requests")
def jobs(c: Caller = Depends(require("run:create"))):
    from .agents import runner
    return {"results": runner.process_requests(c.p, c.token)}


# ---------------------------------------------------------------- 고객상담: 상담 연결 큐
@app.get("/tickets")
def tickets(c: Caller = Depends(require("consult:read"))):
    from .agents.runner import STORE
    names = {cid: cu["name"] for cid, cu in customers().items()}
    out = []
    for t in STORE.tickets():
        reps = [{"run_id": r["run_id"], "shop_id": r["shop_id"], "headline": r["report"]["headline"], "published_at": r["published_at"]}
                for r in STORE.reports(t["customer_id"])]
        out.append(t | {"customer": names.get(t["customer_id"], ""), "reports": reps})
    return {"tickets": out}


class CloseIn(BaseModel):
    memo: str = Field("", max_length=300)


@app.post("/tickets/{tid}/close")
def close_ticket(tid: int, body: CloseIn, c: Caller = Depends(require("consult:write"))):
    from .agents.runner import STORE
    STORE.close_ticket(tid, body.memo, c.p.username)
    return {"ok": True}


# ---------------------------------------------------------------- 운영 콘솔
def _report() -> dict:
    p = ROOT / "eval" / "report.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@app.get("/ops/overview")
def ops_overview(c: Caller = Depends(require("ops:read"))):
    from .a2a.client import BREAKERS, CALLS
    from .agents.runner import STORE
    from .chat.service import CACHE
    from .gateway.gateway import gateway
    from .mcp.servers import commerce_state
    from .ops import tracing
    from .ops.ledger import LEDGER
    from .backends import persistence_status
    from .agents.runner import overnight_status, today_runs
    rows = today_runs()                                    # 오늘 판(보관 제외) — 지난 날 실행은 원장에만 남는다
    by_status: dict = {}
    for r in rows:
        by_status[r["status_label"]] = by_status.get(r["status_label"], 0) + 1
    by_verdict: dict = {}
    for r in rows:
        if r["verdict"]:
            by_verdict[r["verdict"]] = by_verdict.get(r["verdict"], 0) + 1
    g = gateway()
    lat = sorted(r["ms"] for r in rows if r["ms"])
    cs = commerce_state()
    ids = {r["run_id"] for r in rows}
    pays_today = [p for p in cs["payments"] if p["run_id"] in ids]
    refunds_today = [r for r in cs["refunds"] if r["run_id"] in ids]
    by_code: dict = {}
    for r in rows:
        by_code[r["status"]] = by_code.get(r["status"], 0) + 1
    return {"today": settings.today.isoformat(), "persistence": persistence_status(), "runs": len(rows), "by_status": by_status,
            "by_code": by_code, "by_verdict": by_verdict,
            "p50_ms": lat[len(lat) // 2] if lat else 0, "p95_ms": lat[max(int(len(lat) * 0.95) - 1, 0)] if lat else 0,
            "cost": LEDGER.summary(), "cache": CACHE.stats(), "otel": tracing.otel_summary(),
            "gateway": {"calls": len(g.audit), "denied": sum(1 for a in g.audit if a["decision"] == "deny"), "security_events": len(g.security_events)},
            "a2a": {pid: {"breaker": b.state(), "calls": sum(1 for x in CALLS if x["partner"] == pid),
                          "failures": sum(1 for x in CALLS if x["partner"] == pid and x["status"] != "completed")} for pid, b in BREAKERS.items()},
            "commerce": {"published": len(cs["published"]), "payments": len(cs["payments"]), "refunds": len(cs["refunds"]),
                         "gmv": sum(p["amount"] for p in cs["payments"]), "refunded_won": sum(r["amount"] for r in cs["refunds"])},
            "commerce_today": {"published": sum(1 for r in cs["published"] if r["run_id"] in ids), "payments": len(pays_today),
                               "refunds": len(refunds_today), "gmv": sum(p["amount"] for p in pays_today),
                               "refunded_won": sum(r["amount"] for r in refunds_today)},
            "overnight": overnight_status(), "demo": DEMO,
            "feedback": STORE.feedback_summary(), "tickets": sum(1 for t in STORE.tickets() if t["status"] == "open"),
            "last_jobs": state.last_jobs, "jobs": state.jobs_result, "worker": "on" if settings.worker_on else "off", "recent": _names(rows[:30])}


@app.get("/ops/jobs")
def ops_jobs(c: Caller = Depends(require("ops:read"))):
    """오늘 처리할 밤사이 주문과 처리 결과."""
    from .agents.runner import overnight_status
    return {"today": settings.today.isoformat(), "orders": overnight_status(), "last_jobs": state.last_jobs,
            "worker": "on" if settings.worker_on else "off"}


@app.post("/ops/jobs")
def ops_jobs_run(c: Caller = Depends(require("run:create"))):
    """'밤사이 주문 처리' 버튼 — 아직 처리하지 않은 오늘 주문을 지금 처리한다. 작업자 권한으로 돌려 고객이 동의한 제휴 견적까지 붙는다."""
    from .agents.runner import overnight_status
    results = run_jobs_as_service()
    log.info(json.dumps({"event": "ops_jobs", "by": c.p.username, "processed": len(results)}))
    return {"processed": results, "orders": overnight_status()}


@app.post("/ops/demo/reset")
def ops_demo_reset(c: Caller = Depends(require("ops:admin"))):
    """시연 초기화(시연 모드 전용, step-up 필요) — 오늘 판 실행을 보관하고 발행 전 결제는 환불, 장애·서킷을 되돌린다.
    그다음 '밤사이 주문 처리'로 같은 주문을 처음부터 다시 시연할 수 있다. 원장 기록은 지우지 않는다(보관·환불로 남긴다)."""
    from .a2a.client import BREAKERS
    from .agents.runner import archive_today
    from .mcp import servers
    if not DEMO:
        raise HTTPException(403, "시연 모드(DEMO_LOGIN=1)에서만 쓸 수 있습니다")
    out = archive_today(c.p.username)
    servers.FAULTS["mode"] = "none"
    from .a2a.partners import ADMIN_KEY
    for pid in BREAKERS:
        try:
            http, base = _partner_http(pid)
            http.post(f"{base}/admin/faults", json={"mode": "none"}, headers={"X-Admin-Key": ADMIN_KEY})
        except httpx.HTTPError:
            pass
        BREAKERS[pid].reset()
    state.jobs_result = []
    log.info(json.dumps({"event": "demo_reset", "by": c.p.username} | out))
    return out


@app.get("/ops/gateway")
def ops_gateway(c: Caller = Depends(require("ops:read"))):
    from .gateway.gateway import gateway
    from .gateway.security import review_marketplace
    g = gateway()
    return {"registry": g.registry_view(), "attestation": g.attestation(), "audit": g.audit[-60:][::-1],
            "security_events": g.security_events[-30:][::-1], "marketplace": review_marketplace(), "per_min": g.per_min}


@app.get("/ops/a2a")
def ops_a2a(c: Caller = Depends(require("ops:read"))):
    from .a2a.client import BREAKERS, BY_PARTNER, CALLS, TRUST, A2AClient, Permanent, Transient
    from .agents.report import PARTNER_MODE
    out = {}
    for pid, kid in BY_PARTNER.items():
        skill = TRUST[kid]["allowed_skills"][0]
        try:
            card, err = A2AClient(pid).discover(skill), ""
        except (Permanent, Transient) as e:
            card, err = None, str(e)
        out[pid] = {"card": card, "error": err, "breaker": BREAKERS[pid].state(), "failures": BREAKERS[pid].failures,
                    "trust": {k: v for k, v in TRUST[kid].items() if k != "public_pem"}, "calls": [x for x in CALLS[::-1] if x["partner"] == pid][:12]}
    return {"partners": out, "mode": PARTNER_MODE["mode"]}


class FaultIn(BaseModel):
    partner: str = Field(pattern="^(daonbank|mocafe)$")
    mode: str = Field(pattern="^(none|slow|error503|bad_card|tampered_card)$")


def _partner_http(pid: str):
    from .a2a import client as a2ac
    injected = a2ac.TRANSPORT.get(pid)
    return (injected[0], injected[1]) if injected else (httpx.Client(timeout=4), a2ac.partner_url(pid))


@app.post("/ops/a2a/fault")
def ops_fault(body: FaultIn, c: Caller = Depends(require("ops:admin"))):
    """제휴사 장애 주입(시연용) — 운영자 step-up(ops:admin) 필요."""
    from .a2a.partners import ADMIN_KEY
    http, base = _partner_http(body.partner)
    r = http.post(f"{base}/admin/faults", json={"mode": body.mode}, headers={"X-Admin-Key": ADMIN_KEY})
    return {"partner": body.partner, "faults": r.json()}


class ModeIn(BaseModel):
    mode: str = Field(pattern="^(stream|poll|webhook)$")


@app.post("/ops/a2a/mode")
def ops_mode(body: ModeIn, c: Caller = Depends(require("ops:admin"))):
    from .agents.report import PARTNER_MODE
    PARTNER_MODE["mode"] = body.mode
    return PARTNER_MODE


@app.post("/ops/a2a/reset")
def ops_reset(c: Caller = Depends(require("ops:admin"))):
    from .a2a.client import BREAKERS
    for b in BREAKERS.values():
        b.reset()
    return {pid: b.state() for pid, b in BREAKERS.items()}


@app.get("/ops/commerce")
def ops_commerce(c: Caller = Depends(require("ops:read"))):
    from .mcp.servers import commerce_state
    return commerce_state()


class CommerceFaultIn(BaseModel):
    mode: str = Field(pattern="^(none|publish_fail)$")


@app.post("/ops/commerce/fault")
def ops_commerce_fault(body: CommerceFaultIn, c: Caller = Depends(require("ops:admin"))):
    """발행 장애 주입: 서명까지 끝난 리포트가 발행에 실패하면 결제 대금이 자동 환불된다(saga 보상 시연)."""
    from .mcp import servers
    servers.FAULTS["mode"] = body.mode
    return {"faults": servers.FAULTS}


@app.get("/ops/costs")
def ops_costs(c: Caller = Depends(require("ops:read"))):
    from .ops.ledger import LEDGER, PRICES
    return LEDGER.summary() | {"prices": PRICES}


@app.get("/ops/quality")
def ops_quality(c: Caller = Depends(require("ops:read"))):
    from .agents.runner import STORE
    return {"report": _report(), "feedback": STORE.feedback_summary()}


@app.get("/ops/lake")
def ops_lake(c: Caller = Depends(require("report:read"))):
    from .lake.runtime import lake
    if c.p.role == "customer":
        raise HTTPException(403, "임직원 전용")
    L = lake()
    return {"layers": L.report.summary(), "documents": L.documents(c.p.max_class), "max_class": c.p.max_class,
            "chunks": sum(1 for x in L.chunks if CLASS_RANK[x.cls] <= CLASS_RANK[c.p.max_class]), "graph": L.graph.stats(),
            "rejected": L.graph.rejected[:10]}


class CypherIn(BaseModel):
    question: str = Field(min_length=2, max_length=200)


@app.post("/ops/kg")
def ops_kg(body: CypherIn, c: Caller = Depends(require("report:read"))):
    """관계 그래프 콘솔: 질문 → Text2Cypher → 읽기 전용 실행 → DOT. 열람 등급 밖 근거의 관계는 보이지 않는다."""
    from .graph.cypher import run, text2cypher
    from .lake.runtime import lake
    if c.p.role == "customer":
        raise HTTPException(403, "임직원 전용")
    g = lake().graph
    out = [{"intent": i, "cypher": cy, "params": pa} | (lambda r: {"rows": r.rows, "evidence": r.evidence})(run(g, cy, pa, c.p.max_class))
           for i, cy, pa in text2cypher(body.question)]
    focus = g.find_entities_in(body.question)[:4] or None
    return {"results": out, "dot": g.to_dot(focus, c.p.max_class), "stats": g.stats()}


@app.get("/ops/graph")
def ops_graph(c: Caller = Depends(require("report:read"))):
    from .agents.runner import GRAPH
    g = GRAPH.get_graph()
    return {"nodes": [n for n in g.nodes if not n.startswith("__")],
            "edges": [{"from": e.source, "to": e.target, "conditional": e.conditional} for e in g.edges], "mermaid": g.draw_mermaid()}


@app.get("/audit")
def audit(c: Caller = Depends(require("audit:read"))):
    """품질감사(step-up): 서명·2차 확인·환불 기록, 제3자 제공 내역, Gateway 감사 로그."""
    from .agents.runner import STORE
    from .gateway.gateway import gateway
    rows = STORE.list()
    decisions = [{"run_id": r["run_id"], "shop_id": r["shop_id"], "customer_id": r["customer_id"], **e} for r in rows for e in r["log"]]
    from .security.aserver import recent_audit   # 인가 서버가 남긴 로그인·권한 상승 기록
    return {"auth": recent_audit(), "decisions": decisions, "sharing": STORE.sharing(), "gateway": gateway().audit[-100:][::-1],
            "security_events": gateway().security_events[::-1],
            "consultants": {r["shop_id"]: consultant_of(r["shop_id"]) for r in rows}}


# ---------------------------------------------------------------- A2A 웹훅 수신
@app.post("/a2a/webhook")
async def a2a_webhook(request: Request):
    from .a2a.client import WEBHOOK_INBOX, verify_webhook
    raw = await request.body()
    if not verify_webhook(raw, request.headers.get("X-A2A-Signature", ""), request.headers.get("X-A2A-Partner", "")):
        raise HTTPException(401, "서명 검증 실패")
    body = json.loads(raw)
    WEBHOOK_INBOX[body["id"]] = body
    return {"ok": True}
