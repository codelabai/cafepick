"""운영 콘솔 — 대시보드(오늘 판 · 밤사이 주문 처리 · 시연 초기화) · 실행 추적(워터폴) · Gateway/보안 · A2A 제휴사 · 커머스 saga · 비용 · 품질 · Lake/그래프.
화면이 읽는 키는 API 응답(/ops/*)과 같아야 한다 — 예전엔 per_run_avg·dropped·gates.pass 처럼 없는 키를 읽어 0·'-'·빨간 X 가 나왔다(2026-12-16)."""
from __future__ import annotations

import streamlit as st

from cf_client import DEMO, api, get, ss, stepup_form
from cf_shared import STATUS_TONE, empty_state, esc, html, icon, page_head, pill, vpill

BREAKER_KO = {"closed": "정상", "open": "차단", "half_open": "시험"}
KIND_COLOR = {"chain": "#2b2118", "node": "#c0824a", "tool": "#2f5e8f", "llm": "#b57d18", "a2a": "#2e7d4f", "guard": "#b3402e", "human": "#6b4c30"}
KIND_KO = {"chain": "실행", "node": "노드", "tool": "Tool", "llm": "LLM", "a2a": "A2A", "guard": "가드", "human": "사람 결정"}
CONSENT_KO = {"loan": "대출 견적", "franchise": "가맹 견적"}
WAITING = ("pending_consultant", "pending_audit")
CLOSED_BAD = ("refunded", "reject_failed", "publish_failed", "failed", "rejected", "expired")


# ======================================================================= 작은 부품
def kpis(items: list[tuple[str, str, str, str]]) -> None:
    """(아이콘, 이름, 값, 보조 문구)."""
    cells = "".join(f'''<div class="cf-kpi flex items-center gap-3"><span class="flex h-10 w-10 flex-none items-center justify-center rounded-xl bg-caramel/15 text-caramel-dark">{icon(ic)}</span>
        <div class="min-w-0"><span class="cf-kpi-label">{label}</span><b class="cf-kpi-value">{val}</b>
        {f'<span class="block truncate text-[.7rem] text-muted">{sub}</span>' if sub else ""}</div></div>''' for ic, label, val, sub in items)
    cols = {3: "lg:grid-cols-3", 4: "lg:grid-cols-4", 5: "lg:grid-cols-5"}.get(len(items), "")     # Tailwind 스캔용 — 클래스는 완전한 문자열로
    html(f'<div class="grid grid-cols-2 gap-3 {cols}">{cells}</div>')


def card(title: str, body: str, ic: str = "", extra: str = "") -> str:
    head = f'<h3 class="font-bold text-espresso">{icon(ic, "mr-1.5 text-caramel") if ic else ""}{title}</h3>'
    return f'<div class="cf-card {extra}">{head}<div class="mt-2 text-[.84rem] leading-7 text-bean">{body}</div></div>'


def rows(items: list[str]) -> str:
    return "<ul>" + "".join(f'<li class="cf-row text-[.8rem]">{x}</li>' for x in items) + "</ul>" if items else '<p class="text-muted">-</p>'


def bars(data: dict, fmt=lambda v: str(v), color: str = "bg-caramel") -> str:
    if not data:
        return '<p class="text-muted">-</p>'
    top = max(data.values()) or 1
    return "".join(f'''<div class="flex items-center gap-2 py-1 text-[.8rem]"><span class="w-32 flex-none truncate text-bean">{esc(k or "(없음)")}</span>
        <span class="h-2.5 flex-1 overflow-hidden rounded-full bg-foam"><span class="block h-full rounded-full {color}" style="width:{max(v / top * 100, 2):.0f}%"></span></span>
        <b class="w-24 flex-none text-right text-espresso">{fmt(v)}</b></div>''' for k, v in sorted(data.items(), key=lambda kv: -kv[1]))


def table(headers: list[str], body: list[list[str]]) -> str:
    if not body:
        return '<p class="py-2 text-[.82rem] text-muted">기록이 없습니다.</p>'
    th = "".join(f'<th class="border-0 border-b border-solid border-line px-2 py-2 text-left text-[.72rem] font-bold text-muted">{h}</th>' for h in headers)
    tr = "".join("<tr>" + "".join(f'<td class="border-0 border-b border-dashed border-line px-2 py-2 align-top text-[.8rem] text-bean">{c}</td>' for c in r) + "</tr>"
                 for r in body)
    return f'<div class="overflow-x-auto"><table class="w-full border-collapse"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def won(v) -> str:
    return f"{int(v or 0):,}원"


def usd(v) -> str:
    return f"${float(v or 0):.4f}"


def has_admin() -> bool:
    return "ops:admin" in ((ss.oauth or {}).get("scope") or "")


def need_admin(key: str, what: str) -> None:
    """ops:admin 이 필요한 동작이 403 이면 이유를 말하고 그 자리에서 step-up 을 받는다."""
    if ss.get("need_admin") == key and not has_admin():
        st.warning(f"{what}은(는) 운영자 권한 상승(ops:admin)이 필요합니다 — 비밀번호를 다시 입력하면 10분간 열립니다.", icon=":material/lock:")
        stepup_form("ops:admin", key)


def admin_call(key: str, what: str, method: str, path: str, **kw):
    """ops:admin 동작 호출. 403 이면 step-up 폼을 띄우고 None — 예전 버튼은 403 을 무시하고 '적용됨'처럼 안내했다."""
    r = api(method, path, **kw)
    if r.status_code == 403:
        ss.need_admin = key
        st.rerun()
    ss.need_admin = None
    return r


# ======================================================================= 페이지
def ops_page() -> None:
    ov = get("/ops/overview", {}) or {}
    ps = ov.get("persistence") or {}
    store = "Postgres" if ps.get("postgres") else "로컬 파일"
    page_head("OPERATIONS", "운영 콘솔",
              f"{esc(ov.get('today', ''))} 오늘 판 — 밤사이 주문 처리 · 실행 추적 · Gateway · A2A 제휴사 · 커머스 saga · 비용 · 품질을 한곳에서 봅니다. "
              "장애 주입·시연 초기화는 권한 상승(ops:admin) 후에만 됩니다.",
              pill(f"원장 {store}", "dark", "database") + pill(f"작업자 {ov.get('worker', '-')}", "green" if ov.get("worker") == "on" else "gray", "moon")
              + (pill("시연 모드", "amber", "flask") if ov.get("demo") else ""))
    tabs = st.tabs(["대시보드", "실행 추적", "Gateway · 보안", "A2A 제휴사", "커머스 · saga", "비용", "품질 · Release Gate", "Lake · 관계 그래프"])
    with tabs[0]:
        dashboard(ov)
    with tabs[1]:
        traces()
    with tabs[2]:
        gateway_tab()
    with tabs[3]:
        a2a_tab()
    with tabs[4]:
        commerce_tab()
    with tabs[5]:
        costs_tab()
    with tabs[6]:
        quality_tab()
    with tabs[7]:
        lake_tab()


# ----------------------------------------------------------------------- 대시보드
def dashboard(ov: dict) -> None:
    code = ov.get("by_code") or {}
    ct = ov.get("commerce_today") or {}
    cost = ov.get("cost") or {}
    kpis([("chart-simple", "오늘 분석", f"{ov.get('runs', 0)}건", f"판정 {sum((ov.get('by_verdict') or {}).values())}건"),
          ("signature", "서명 · 감사 대기", f"{sum(code.get(s, 0) for s in WAITING)}건",
           f"서명 {code.get('pending_consultant', 0)} · 감사 {code.get('pending_audit', 0)}"),
          ("circle-check", "발행 완료", f"{code.get('published', 0)}건", "고객 앱에 도착"),
          ("rotate-left", "반려 · 실패", f"{sum(code.get(s, 0) for s in CLOSED_BAD)}건", "결제는 자동 환불")])
    html('<div class="h-1"></div>')
    kpis([("cash-register", "오늘 결제", won(ct.get("gmv")), f"{ct.get('payments', 0)}건 · 건당 49,000원"),
          ("hand-holding-dollar", "오늘 환불", won(ct.get("refunded_won")), f"{ct.get('refunds', 0)}건"),
          ("coins", "건당 비용", usd(cost.get("per_verdict_usd")), f"예산 {usd(cost.get('budget_per_verdict'))} 이하"),
          ("stopwatch", "생성 시간 p50", f"{(ov.get('p50_ms') or 0) / 1000:.2f}초", f"p95 {(ov.get('p95_ms') or 0) / 1000:.2f}초")])

    left, right = st.columns([1.25, 1], gap="medium")
    with left, st.container(key="card-jobs"):
        overnight(ov.get("overnight") or [], ov)
    with right:
        html(card("상태별 분포", bars(ov.get("by_status") or {}, lambda v: f"{v}건"), "layer-group")
             + '<div class="h-3"></div>'
             + card("판정 분포", bars(ov.get("by_verdict") or {}, lambda v: f"{v}건", "bg-leaf"), "scale-balanced"))

    recent = ov.get("recent") or []
    body = [[f'<code class="cf-hash">{esc(r["run_id"])}</code>', esc(r.get("customer", "")),
             f'{esc(r.get("district_name") or "")} <span class="text-muted">{esc(r["shop_id"])}</span>', esc(r.get("consultant_name") or r.get("consultant", "")),
             pill(r.get("status_label", ""), STATUS_TONE.get(r["status"], "gray")),
             vpill(r["verdict"], r.get("score")) if r.get("verdict") else "-",
             str(r.get("revisions") or 0), f'{(r.get("ms") or 0) / 1000:.2f}초',
             "요청" if r.get("mode") == "request" else "주문" if r.get("mode") == "on_demand" else esc(r.get("mode", ""))]
            for r in recent]
    html('<div class="h-3"></div>' + card(f"오늘 실행 {len(recent)}건", table(["실행", "고객", "점포", "담당", "상태", "판정", "재작성", "소요", "경로"], body), "list-check"))

    gw = ov.get("gateway") or {}
    cache = ov.get("cache") or {}
    otel = ov.get("otel") or {}
    fb = ov.get("feedback") or {}
    a2a = ov.get("a2a") or {}
    ps = ov.get("persistence") or {}
    redis = "Redis" if (ps.get("redis") or {}).get("backend") == "redis" else "메모리"
    graph = "Neo4j" if (ps.get("neo4j") or {}).get("backend") == "neo4j" else "인메모리"
    cm = ov.get("commerce") or {}
    positive = "-" if fb.get("positive") is None else f'{fb["positive"] * 100:.0f}%'
    html('<div class="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">'
         + card("Gateway", f'Tool 호출 <b>{gw.get("calls", 0)}</b> · 거부 <b>{gw.get("denied", 0)}</b> · 보안 이벤트 <b>{gw.get("security_events", 0)}</b>', "shield-halved")
         + card("A2A 제휴사", "<br>".join(f'{esc(pid)} {pill(BREAKER_KO.get(v["breaker"], v["breaker"]), "green" if v["breaker"] == "closed" else "red")} '
                                          f'호출 {v["calls"]} · 실패 {v["failures"]}' for pid, v in a2a.items()) or "-", "plug-circle-bolt")
         + card("관측 · 캐시", f'OTel span <b>{otel.get("spans", 0)}</b> · GenAI span <b>{otel.get("genai_spans", 0)}</b> <span class="text-muted">(끝난 실행만 내보냄)</span><br>'
                f'시맨틱 캐시 적중률 <b>{(cache.get("hit_rate") or 0) * 100:.0f}%</b> ({esc(cache.get("backend", ""))})', "eye")
         + card("고객 반응", f'피드백 <b>{fb.get("count", 0)}</b>건 · 긍정률 <b>{positive}</b> · '
                f'반려 <b>{fb.get("rejects", 0)}</b><br>열린 상담 티켓 <b>{ov.get("tickets", 0)}</b>건', "comments")
         + card("누적 원장(전체 기간)", f'결제 <b>{cm.get("payments", 0)}</b> · 발행 <b>{cm.get("published", 0)}</b> · 환불 <b>{cm.get("refunds", 0)}</b><br>'
                f'GMV <b>{won(cm.get("gmv"))}</b> · 환불액 <b>{won(cm.get("refunded_won"))}</b>', "book")
         + card("저장소", f'원장 <b>{"Postgres " + esc(ps.get("database", "")) if ps.get("postgres") else "SQLite + JSONL"}</b><br>'
                f'캐시·세션 <b>{redis}</b> · 지식 그래프 <b>{graph}</b>', "database")
         + "</div>")


def overnight(orders: list[dict], ov: dict) -> None:
    todo = [o for o in orders if not o.get("run_id")]
    html(f'''<div class="flex items-start justify-between gap-3"><div><h3 class="font-bold text-espresso">{icon("moon", "mr-1.5 text-caramel")}밤사이 주문 처리</h3>
      <p class="mt-1 text-[.78rem] leading-6 text-muted">전날 밤 결제(건당 49,000원)된 심화 리포트 주문입니다. 작업자 권한으로 분석을 시작해
      고객이 동의한 제휴 견적까지 붙고, 분석이 끝나면 담당 컨설턴트의 <b>서명 대기</b>로 갑니다.</p></div>
      {pill(f"미처리 {len(todo)}건", "amber") if todo else pill("오늘 처리 완료", "green", "check")}</div>''')
    items = []
    for o in orders:
        cons = " ".join(pill(CONSENT_KO.get(c, c), "blue") for c in o.get("consents") or []) or pill("견적 동의 없음", "gray")
        if o.get("run_id"):
            state = (vpill(o["verdict"], o.get("score")) if o.get("verdict") else "") + " " + pill(o.get("status_label") or "-", STATUS_TONE.get(o.get("status"), "gray"))
            sub = f'<code class="cf-hash">{esc(o["run_id"])}</code> · {esc(o.get("headline") or "")}'
        else:
            state, sub = pill("미처리", "gray"), f'주문 {esc((o.get("ordered_at") or "")[:16].replace("T", " "))} · {esc(o.get("concept") or "")}'
        items.append(f'''<div class="flex w-full flex-wrap items-center justify-between gap-2"><div class="min-w-0">
            <b class="text-espresso">{esc(o.get("customer", ""))}</b> → <b class="text-espresso">{esc(o["shop_id"])}</b> {cons}
            <div class="truncate text-[.74rem] text-muted">{sub}</div></div><div class="flex flex-wrap gap-1">{state}</div></div>''')
    html(rows(items))
    with st.container(horizontal=True):
        if st.button(f"밤사이 주문 {len(todo)}건 처리" if todo else "모두 처리됨", key="jobs_run", type="primary", icon=":material/play_circle:",
                     disabled=not todo):
            with st.spinner(f"주문 {len(todo)}건 분석 중… (주문마다 수 초, 실제 LLM 이면 1분 안팎)"):
                r = api("POST", "/ops/jobs")
            if r.status_code == 200:
                done = r.json().get("processed") or []
                bad = [p for p in done if p.get("error")]
                ss.flash = f"밤사이 주문 {len(done)}건 처리 — 서명 대기 {len(done) - len(bad)}건" + (f" · 실패 {len(bad)}건(자동 환불)" if bad else "")
            else:
                st.error(f"처리 실패 — {r.status_code} {r.text[:160]}")
                return
            st.rerun()
        if DEMO and st.button("시연 초기화", key="demo_reset", icon=":material/restart_alt:",
                              help="오늘 판 실행을 보관하고 발행 전 결제는 환불 · 장애와 서킷을 되돌립니다. 그다음 밤사이 주문을 처음부터 다시 처리할 수 있습니다(ops:admin)."):
            r = admin_call("reset", "시연 초기화", "POST", "/ops/demo/reset")
            if r is not None and r.status_code == 200:
                o = r.json()
                ss.flash = f"시연 초기화 — 오늘 판 {o['archived']}건 보관 · 발행 전 결제 {o['refunded']}건 환불({won(o['refunded_won'])}). 이제 '밤사이 주문 처리'를 누르세요"
                st.rerun()
    need_admin("reset", "시연 초기화")
    html(f'<p class="mt-1 text-[.72rem] text-muted">작업자 {esc(ov.get("worker", "-"))} · 마지막 자동 처리 기준일 {esc(ov.get("last_jobs") or "-")} · '
         '같은 주문은 하루 한 번만 결제·분석합니다(두 번 눌러도 중복 결제 없음)</p>')


# ----------------------------------------------------------------------- 실행 추적
def traces() -> None:
    runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"]
    if not runs:
        empty_state("route", "오늘 실행이 없습니다", "대시보드의 '밤사이 주문 처리'를 누르거나 고객이 주문하면 실행 추적이 쌓입니다.")
        return
    label = {r["run_id"]: f'{r["run_id"]} · {r.get("customer", "")} · {r.get("headline") or r["shop_id"]}' for r in runs}
    sel = st.selectbox("실행 선택", list(label), format_func=label.get, key="trace_sel")
    tree = (get(f"/runs/{sel}/trace", {}) or {}).get("tree") or []
    if not tree:
        st.info("이 실행의 추적 기록이 없습니다.")
        return
    total = max((n["offset_ms"] + n["ms"]) for n in tree) or 1
    run = get(f"/runs/{sel}", {}) or {}                     # 서명 대기 중인 실행은 추적이 열려 있어 비용이 루트에 아직 없다 — 원장 값을 쓴다
    root = tree[0]
    attrs = root.get("attrs") or {}
    kinds: dict = {}
    for n in tree:
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
    kpis([("stopwatch", "총 소요", f"{total / 1000:.2f}초", ""), ("diagram-project", "span", f"{len(tree)}개", " · ".join(f"{KIND_KO.get(k, k)} {v}" for k, v in kinds.items())),
          ("flag-checkered", "상태", esc(run.get("status_label") or attrs.get("outcome") or root.get("status", "")), ""),
          ("coins", "비용", usd(attrs.get("cost_usd") or run.get("cost_usd")), f'재작성 {run.get("revisions", 0)}회')])
    legend = " ".join(f'<span class="mr-3 inline-flex items-center gap-1 text-[.72rem] text-muted"><span class="inline-block h-2.5 w-2.5 rounded-sm" style="background:{c}"></span>{KIND_KO[k]}</span>'
                      for k, c in KIND_COLOR.items())
    lines = []
    for n in tree[:90]:
        left, width = n["offset_ms"] / total * 100, max(n["ms"] / total * 100, .4)
        a = n.get("attrs") or {}
        note = a.get("decision") or a.get("denied") or a.get("model") or a.get("by") or ""
        lines.append(f'''<div class="flex items-center gap-2 py-[3px] text-[.74rem]">
          <span class="w-64 flex-none truncate text-bean" style="padding-left:{n["depth"] * 12}px" title="{esc(n["name"])}">{esc(n["name"])}</span>
          <span class="relative h-3 flex-1 rounded bg-foam"><span class="absolute top-0 h-3 rounded" style="left:{left:.2f}%;width:{width:.2f}%;background:{KIND_COLOR.get(n["kind"], "#7a6c5c")}"></span></span>
          <span class="w-16 flex-none text-right text-muted">{n["ms"]:.0f}ms</span><span class="w-20 flex-none truncate text-[.7rem] text-muted">{esc(note)}</span></div>''')
    html(card("워터폴 — 노드 · Tool · LLM · A2A · 사람 결정", f'<div class="mb-2">{legend}</div>' + "".join(lines), "chart-gantt"))
    g = get("/ops/graph", {}) or {}
    if g:
        with st.expander("에이전트 흐름도(LangGraph) · Mermaid 소스", icon=":material/account_tree:"):
            html(f'<p class="text-[.82rem] text-bean">{" → ".join(esc(x) for x in g.get("nodes", []))}</p>')
            st.code(g.get("mermaid", ""), language="text")


# ----------------------------------------------------------------------- Gateway · 보안
def gateway_tab() -> None:
    gw = get("/ops/gateway", {}) or {}
    if not gw:
        return
    reg, att, mk = gw.get("registry") or [], gw.get("attestation") or {}, gw.get("marketplace") or []
    risk_tone = {"high": "red", "medium": "amber"}
    trusted = sum(1 for v in att.values() if v.get("status") == "trusted")
    kpis([("toolbox", "등록 Tool", f"{len(reg)}개", f"서버 {len(att)}개"), ("fingerprint", "서버 지문", f"{trusted}/{len(att)} trusted", "바뀐 서버의 Tool 은 자동 비활성"),
          ("user-check", "사람 승인 Tool", f"{sum(1 for t in reg if t.get('approval') == '사람 승인 토큰')}개", "commerce(결제·발행·환불·취소)"),
          ("gauge-high", "호출 한도", f"분당 {gw.get('per_min', '-')}회", "주체별")])
    left, right = st.columns([1.6, 1], gap="medium")
    with left:
        body = [[f'<b class="text-espresso">{esc(t["tool"])}</b><div class="text-[.72rem] text-muted">{esc((t.get("description") or "")[:70])}</div>',
                 esc(t.get("scopes") or "공개"), pill(f'{t.get("risk", "low")} {t.get("score", 0)}', risk_tone.get(t.get("risk"), "gray")), esc(t.get("approval", "")),
                 pill("사용", "green") if t.get("enabled") else pill("비활성", "red")] for t in reg]
        html(card(f"Tool 레지스트리 — {len(reg)}개", table(["Tool", "scope", "위험", "승인", "상태"], body), "toolbox"))
    with right:
        html(card("서버 지문(Attestation)", " ".join(pill(k, "green" if v.get("status") == "trusted" else "red", "check" if v.get("status") == "trusted" else "xmark")
                                                    for k, v in att.items()) or "-", "fingerprint")
             + '<div class="h-3"></div>'
             + card("마켓플레이스 Tool 심사", table(["Tool", "점수", "판정", "걸린 규칙"],
                                               [[esc(m["name"]), str(m.get("score", 0)), pill(m.get("decision", ""), "green" if m.get("decision") == "등록 가능" else "red"),
                                                 esc(", ".join(m.get("rules") or []) or "-")] for m in mk]), "store")
             + '<div class="h-3"></div>'
             + card(f'보안 이벤트 {len(gw.get("security_events") or [])}건',
                    rows([f'<span class="text-muted">{esc(e["ts"])}</span> <b>{esc(e["kind"])}</b> {esc(e.get("tool", ""))} · {esc(e.get("run_id", ""))} '
                          f'<span class="text-muted">{esc(", ".join(e["detail"]) if isinstance(e.get("detail"), list) else str(e.get("detail", ""))[:60])}</span>'
                          for e in (gw.get("security_events") or [])[:10]]), "triangle-exclamation", "border-berry/40"))
    audit = gw.get("audit") or []
    html('<div class="h-3"></div>' + card(f"Gateway 감사 로그(최근 {min(len(audit), 20)}건)", table(
        ["시각", "주체", "Tool", "결정", "사유", "실행"],
        [[esc(a["ts"]), f'{esc(a["user"])}<div class="text-[.7rem] text-muted">{esc(a.get("actor", ""))}</div>', esc(a["tool"]),
          pill(a["decision"], "green" if a["decision"] == "allow" else "red"), esc(a.get("reason", "")[:60]), esc(a.get("run_id", ""))] for a in audit[:20]]),
        "clipboard-list"))


# ----------------------------------------------------------------------- A2A
def a2a_tab() -> None:
    data = get("/ops/a2a", {}) or {}
    parts = data.get("partners") or {}
    cards = []
    for pid, info in parts.items():
        c, trust = info.get("card") or {}, info.get("trust") or {}
        calls = info.get("calls") or []
        head = (f'{pill("서명된 Agent Card", "green", "certificate") if c else pill("연결 실패", "red")} '
                f'서킷 {pill(BREAKER_KO.get(info["breaker"], info["breaker"]), "green" if info["breaker"] == "closed" else "red")} 연속 실패 {info.get("failures", 0)}'
                f'<div class="mt-1 text-[.78rem] text-muted">{esc(c.get("name", ""))} v{esc(c.get("version", ""))} · 지문 {esc(c.get("hash", ""))} · 계약 '
                f'<b>{esc(trust.get("contract", ""))}</b><br>보내는 항목(계약): <code>{esc(", ".join(trust.get("fields", [])))}</code></div>')
        body = [[esc(x["ts"]), esc(x.get("skill", "")), esc(x.get("mode", "")), pill(x["status"], "green" if x["status"] == "completed" else "red"),
                 f'{x.get("attempts", 1)}' + (f' <span class="text-muted">대기 {esc(x.get("waits"))}</span>' if x.get("waits") else ""),
                 f'<b class="text-berry">{esc(", ".join(x.get("dropped_fields") or []) or "-")}</b>', f'{x.get("ms", 0):.0f}ms'] for x in calls[:8]]
        cards.append(card(f'{esc(c.get("provider") or trust.get("partner") or pid)}', head + table(["시각", "스킬", "방식", "결과", "시도", "버린 항목", "소요"], body), "building"))
    html(f'<div class="grid gap-3 lg:grid-cols-2">{"".join(cards)}</div>' if cards else "")
    with st.container(key="card-fault"):
        html(f'<h3 class="font-bold text-espresso">{icon("bolt", "mr-1.5 text-berry")}장애 주입(시연)</h3>'
             '<p class="text-[.8rem] text-muted">운영자도 권한 상승(<code>ops:admin</code>) 없이는 못 합니다. 시연 뒤 반드시 정상으로 되돌리고 서킷을 초기화하세요.</p>')
        with st.container(horizontal=True, vertical_alignment="bottom"):
            partner = st.selectbox("제휴사", ["daonbank", "mocafe"], format_func=lambda x: {"daonbank": "다온은행", "mocafe": "모카빈"}[x], width=180)
            mode = st.selectbox("장애", ["none", "error503", "slow", "bad_card", "tampered_card"], width=240,
                                format_func=lambda x: {"none": "정상", "error503": "503 장애", "slow": "응답 지연", "bad_card": "카드 서명 깨짐",
                                                       "tampered_card": "카드 변조(받는 데이터 확대)"}[x])
            if st.button("적용 (ops:admin)", key="fault_apply", type="primary"):
                r = admin_call("fault", "제휴사 장애 주입", "POST", "/ops/a2a/fault", json={"partner": partner, "mode": mode})
                if r is not None:
                    ss.flash = f"장애 주입: {partner} → {mode}"
                    st.rerun()
        need_admin("fault", "제휴사 장애 주입")
        with st.container(horizontal=True):
            if st.button(f"전달 방식 전환 (현재 {data.get('mode') or 'stream'})", key="a2a_mode", icon=":material/swap_horiz:"):
                nxt = {"stream": "poll", "poll": "webhook", "webhook": "stream"}[data.get("mode") or "stream"]
                api("POST", "/ops/a2a/mode", json={"mode": nxt})
                ss.flash = f"A2A 전달 방식: {nxt}"
                st.rerun()
            if st.button("서킷 초기화", key="a2a_reset", icon=":material/restart_alt:"):
                api("POST", "/ops/a2a/reset")
                ss.flash = "서킷을 초기화했습니다"
                st.rerun()


# ----------------------------------------------------------------------- 커머스 · saga
def commerce_tab() -> None:
    cm = get("/ops/commerce", {}) or {}
    pays, refunds, pubs = cm.get("payments") or [], cm.get("refunds") or [], cm.get("published") or []
    fault = (cm.get("faults") or {}).get("mode", "none")
    kpis([("credit-card", "결제", f"{len(pays)}건", won(sum(p["amount"] for p in pays))), ("paper-plane", "발행", f"{len(pubs)}건", "발행 후 환불 불가(제2조)"),
          ("rotate-left", "환불", f"{len(refunds)}건", won(sum(r["amount"] for r in refunds))),
          ("bolt", "발행 장애 모드", fault, f"원장 {cm.get('ledger_backend', '')}")])
    left, right = st.columns([1.5, 1], gap="medium")
    with left:
        body = [[f'<code class="cf-hash">{esc(p["payment_id"])}</code>', esc(p["run_id"]), f'{esc(p["customer_id"])} · {esc(p["shop_id"])}', won(p["amount"]),
                 esc(str(p.get("at", ""))[:16].replace("T", " ")), pill("환불됨", "red") if p.get("refunded") else pill("유지", "green")] for p in pays[::-1][:15]]
        html(card(f"결제 원장(최근 {min(len(pays), 15)}건)", table(["결제", "실행", "고객 · 점포", "금액", "시각", "상태"], body), "cash-register"))
        rb = [[esc(r.get("refund_id", "")), esc(r["run_id"]), won(r["amount"]), f'<span class="text-berry">{esc(r.get("reason", "")[:70])}</span>'] for r in refunds[::-1][:10]]
        html('<div class="h-3"></div>' + card(f"환불(최근 {min(len(refunds), 10)}건)", table(["환불", "실행", "금액", "사유"], rb), "rotate-left"))
    with right, st.container(key="card-saga"):
        html(f'<h3 class="font-bold text-espresso">{icon("arrows-rotate", "mr-1.5 text-caramel")}saga 보상 시연</h3>'
             '<p class="text-[.8rem] leading-6 text-muted">발행 장애를 주입한 뒤 컨설턴트가 서명하면 발행이 실패하고, 서명 순간 받은 같은 승인 토큰으로 '
             '결제 대금 49,000원이 자동 전액 환불됩니다.</p>'
             f'<div class="mt-1 text-sm">현재 장애 모드 {pill(fault, "red" if fault != "none" else "green")}</div>')
        with st.container(horizontal=True):
            if st.button("발행 장애 주입", key="pub_fault", type="primary", icon=":material/bolt:"):
                if admin_call("saga", "발행 장애 주입", "POST", "/ops/commerce/fault", json={"mode": "publish_fail"}) is not None:
                    ss.flash = "발행 장애 주입 — 서명된 리포트가 발행에 실패하면 자동 환불됩니다"
                    st.rerun()
            if st.button("장애 해제", key="pub_clear", icon=":material/healing:"):
                if admin_call("saga", "발행 장애 해제", "POST", "/ops/commerce/fault", json={"mode": "none"}) is not None:
                    ss.flash = "발행 장애를 해제했습니다"
                    st.rerun()
        need_admin("saga", "발행 장애 주입·해제")


# ----------------------------------------------------------------------- 비용
def costs_tab() -> None:
    c = get("/ops/costs", {}) or {}
    if not c:
        return
    kpis([("sack-dollar", "총 비용(오늘)", usd(c.get("total_usd")), f"하루 예산 ${c.get('budget_daily', 0):.2f}"),
          ("receipt", "판정 1건 평균", usd(c.get("per_verdict_usd")), f"예산 {usd(c.get('budget_per_verdict'))}"),
          ("arrow-right-arrow-left", "토큰", f"{c.get('tokens_in', 0):,} / {c.get('tokens_out', 0):,}", "입력 / 출력"),
          ("piggy-bank", "절감", usd((c.get("batch_saving_usd") or 0) + (c.get("cache_saving_usd") or 0)),
           f"배치 {usd(c.get('batch_saving_usd'))} · 캐시 {usd(c.get('cache_saving_usd'))}")])
    a, b, d = st.columns(3, gap="medium")
    a.html(card("에이전트별", bars(c.get("by_agent") or {}, usd), "robot"))
    b.html(card("모델 등급별", bars(c.get("by_model") or {}, usd, "bg-sky"), "layer-group"))
    d.html(card("고객별", bars({(k or "공용(챗·점검)"): v for k, v in (c.get("by_customer") or {}).items()}, usd, "bg-leaf"), "users"))


# ----------------------------------------------------------------------- 품질
def quality_tab() -> None:
    q = get("/ops/quality", {}) or {}
    rep = q.get("report") or {}
    rel = rep.get("release") or {}
    if not rel:
        empty_state("clipboard-question", "eval/report.json 이 아직 없습니다", "평가(python -m eval.run_eval)를 먼저 실행하세요.")
        return
    gates = rel.get("gates") or {}
    g, sim = rep.get("golden") or {}, rep.get("simulation") or {}
    sec = (rep.get("security") or {}).get("scenarios") or {}
    kpis([("flag-checkered", "Release Gate", "배포 가능" if rel.get("release") else "배포 보류", f'{sum(1 for v in gates.values() if v.get("result") == "pass")}/{len(gates)} 통과'),
          ("list-check", "골든셋", f'{g.get("passed", 0)}/{g.get("total", 0)}', f'통과율 {g.get("pass_rate", 0) * 100:.0f}%'),
          ("users-viewfinder", "사용자 시뮬레이션", f'{sim.get("total", 0)}건', f'통과율 {(sim.get("pass_rate") or 0) * 100:.0f}%'),
          ("shield", "OWASP LLM Top 10", f'{sum(1 for v in sec.values() if v)}/{len(sec)}', "방어 시나리오")])
    body = [[f'<b class="text-espresso">{esc(name)}</b>', esc(v.get("desc", "")), f'<b>{esc(v.get("value"))}</b>', esc(v.get("threshold")),
             pill("pass", "green", "check") if v.get("result") == "pass" else pill(v.get("result", "fail"), "red", "xmark")] for name, v in gates.items()]
    html(card(f'Release Gate {pill("배포 가능", "green") if rel.get("release") else pill("배포 보류", "red")} '
              f'<span class="text-[.76rem] font-normal text-muted">평가 {esc(rep.get("generated", "")[:16])} · 모델 {esc(rep.get("model", ""))}</span>',
              table(["게이트", "측정", "값", "기준", "결과"], body), "shield-halved"))
    html('<div class="h-3"></div>' + card("OWASP LLM Top 10 방어", rows([f'{icon("circle-check", "mt-1 text-leaf") if ok else icon("circle-xmark", "mt-1 text-berry")}<span>{esc(k)}</span>'
                                                                      for k, ok in sec.items()]), "user-shield"))
    fb = q.get("feedback") or {}
    if fb.get("count"):
        html('<div class="h-3"></div>' + card("고객 피드백", f'{fb["count"]}건 · 긍정률 {(fb.get("positive") or 0) * 100:.0f}% · 반려 {fb.get("rejects", 0)}건', "comments"))


# ----------------------------------------------------------------------- Lake · 관계 그래프
def lake_tab() -> None:
    lk = get("/ops/lake", {}) or {}
    if not lk:
        return
    lay, gr = lk.get("layers") or {}, lk.get("graph") or {}
    kpis([("database", "원천 문서", str(lay.get("raw_files", "-")), " · ".join(f"{k} {v}" for k, v in (lay.get("by_format") or {}).items())),
          ("filter", "정제 · 청크", f'{lay.get("clean_docs", "-")} · {lk.get("chunks", "-")}', f'열람 등급 {esc(lk.get("max_class", ""))}'),
          ("eye", "OCR 검토 대기", f'{len(lay.get("review") or [])}건', " · ".join(f'{r["doc_id"]} {r["page"]}쪽 {r["confidence"]}' for r in lay.get("review") or [])),
          ("diagram-project", "관계 그래프", f'노드 {gr.get("nodes", "-")} · 관계 {gr.get("edges", "-")}', f'버린 항목 {gr.get("rejected", 0)}')])
    a, b, c = st.columns(3, gap="medium")
    a.html(card("분류 등급", bars(lay.get("by_class") or {}, lambda v: f"{v}건"), "lock"))
    b.html(card("마스킹(개인정보)", bars(lay.get("masked") or {}, lambda v: f"{v}건", "bg-berry"), "mask"))
    c.html(card("그래프 노드", bars(gr.get("by_label") or {}, lambda v: f"{v}개", "bg-sky"), "circle-nodes"))
    with st.form("kg_form", border=False):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            question = st.text_input("관계 그래프에 물어보기(Text2Cypher)", placeholder="모카빈 가맹본부 폐점률은?")
            asked = st.form_submit_button("질의", type="primary", icon=":material/hub:")
    if asked and question.strip():
        kg = api("POST", "/ops/kg", json={"question": question.strip()}).json()
        for r in kg.get("results", []):
            body = f'<code class="cf-hash">{esc(r["cypher"][:160])}</code>' + rows([" · ".join(f"{esc(k)}={esc(v)}" for k, v in row.items()) for row in r["rows"][:5]])
            html(card(f'{esc(r["intent"])} — {len(r["rows"])}행', body, "circle-nodes"))
        if not kg.get("results"):
            st.info("그래프에서 답을 찾지 못했습니다.")
    docs = lk.get("documents") or []
    tone = {"public": "green", "internal": "amber", "restricted": "red"}
    html(card(f"문서 {len(docs)}건", table(["문서", "분류", "등급", "청크", "날짜"],
                                         [[f'<b class="text-espresso">{esc(d.get("title", ""))}</b> <span class="text-muted">{esc(d.get("doc_id", ""))}</span>',
                                           esc(d.get("category", "")), pill(d.get("class", ""), tone.get(d.get("class"), "gray")), str(d.get("chunks", "")),
                                           esc(d.get("date", ""))] for d in docs]), "folder-tree"))
