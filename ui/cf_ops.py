"""운영 콘솔 — 대시보드 · 실행 추적 · Gateway/보안 · A2A 제휴사 · 커머스 saga · 비용 · 품질 · Lake/그래프."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, ss, step_up
from cf_shared import empty_state, esc, html, icon, page_head, pill

BREAKER_KO = {"closed": "정상", "open": "차단", "half_open": "시험"}


def kpis(items: list[tuple[str, str, str]]) -> None:
    cells = "".join(f'''<div class="cf-kpi flex items-center gap-3"><span class="flex h-10 w-10 flex-none items-center justify-center rounded-xl bg-caramel/15 text-caramel-dark">{icon(ic)}</span>
        <div><span class="cf-kpi-label">{label}</span><b class="cf-kpi-value">{val}</b></div></div>''' for ic, label, val in items)
    cols = {3: "lg:grid-cols-3", 4: "lg:grid-cols-4"}.get(len(items), "")     # Tailwind 스캔용 — 클래스는 완전한 문자열로
    html(f'<div class="grid grid-cols-2 gap-3 {cols}">{cells}</div>')


def card(title: str, body: str, ic: str = "", extra: str = "") -> str:
    head = f'<h3 class="font-bold text-espresso">{icon(ic, "mr-1.5 text-caramel") if ic else ""}{title}</h3>'
    return f'<div class="cf-card {extra}">{head}<div class="mt-2 text-[.84rem] leading-7 text-bean">{body}</div></div>'


def rows(items: list[str]) -> str:
    return "<ul>" + "".join(f'<li class="cf-row text-[.8rem]">{x}</li>' for x in items) + "</ul>"


def ops_page() -> None:
    page_head("OPERATIONS", "운영 콘솔", "실행 추적 · Gateway · A2A 제휴사 · 커머스 saga · 비용 · 품질을 한곳에서 봅니다. 장애 주입은 step-up(ops:admin) 후에만 가능합니다.")
    tabs = st.tabs(["대시보드", "실행 추적", "Gateway · 보안", "A2A 제휴사", "커머스 · saga", "비용", "품질 · Release Gate", "Lake · 관계 그래프"])
    with tabs[0]:
        ov = get("/ops/overview", {}) or {}
        kpis([("chart-simple", "오늘 분석", f"{ov.get('runs', 0)}건"), ("stopwatch", "평균 생성", f"{ov.get('p50_ms', 0):.0f}ms"),
              ("coins", "건당 비용", f"${(ov.get('cost') or {}).get('per_run_avg', 0):.4f}"), ("ban", "Gateway 거부", f"{(ov.get('gateway') or {}).get('denied', 0)}건")])
        cm = ov.get("commerce") or {}
        a2a = ov.get("a2a") or {}
        persistence = ov.get("persistence") or {}
        ledger_backend = "Postgres " + str(persistence.get("database", "")) if persistence.get("postgres") else "로컬 SQLite+JSONL"
        redis_backend = "Redis" if (persistence.get("redis") or {}).get("backend") == "redis" else "메모리"
        graph_backend = "Neo4j" if (persistence.get("neo4j") or {}).get("backend") == "neo4j" else "인메모리"
        backend = f"원장 {ledger_backend} · 캐시/세션 {redis_backend} · 그래프 {graph_backend}"
        jobs = [f"{esc(j.get('customer_id', ''))} → {esc(j.get('shop_id', ''))}: {esc(j.get('status', j.get('error', '')))}" for j in (ov.get("jobs") or [])]
        html(f'''<div class="mt-1 grid gap-3 md:grid-cols-2">
          {card("상태별", " · ".join(f"{esc(k)} <b>{v}</b>" for k, v in (ov.get("by_status") or {}).items()) or "-", "layer-group")}
          {card("커머스 · 원장 저장소", f'결제 <b>{cm.get("payments", 0)}</b>건 · 발행 <b>{cm.get("published", 0)}</b>건 · 환불 <b>{cm.get("refunds", 0)}</b>건<br>'
                f'GMV <b>{cm.get("gmv", 0):,}</b>원 · 환불액 <b>{cm.get("refunded_won", 0):,}</b>원<br><span class="text-muted">저장소: {esc(backend)}</span>', "cash-register")}
          {card("밤사이 주문 처리(작업자)", f'기준일 {esc(ov.get("last_jobs") or "-")} · worker {esc(ov.get("worker"))}' + rows(jobs), "moon")}
          {card("A2A 서킷", " · ".join(f'{esc(pid)} {pill(BREAKER_KO.get(v["breaker"], v["breaker"]), "green" if v["breaker"] == "closed" else "red")} 호출 {v["calls"]}·실패 {v["failures"]}'
                                      for pid, v in a2a.items()) or "-", "plug-circle-bolt")}</div>''')
    with tabs[1]:
        g = get("/ops/graph", {}) or {}
        if g:
            html(card("에이전트 흐름도(LangGraph)", " → ".join(esc(n) for n in g.get("nodes", [])), "diagram-project"))
            with st.expander("Mermaid 소스", icon=":material/code:"):
                st.code(g.get("mermaid", ""), language="text")
        runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"][:8]
        if runs:
            with st.container(horizontal=True, vertical_alignment="bottom"):
                sel = st.selectbox("실행 선택", [r["run_id"] for r in runs], width=260)
                show = st.button("추적 보기", key="trace_btn", type="primary", icon=":material/account_tree:")
            if show:
                st.json((get(f"/runs/{sel}/trace", {}) or {}).get("tree") or {})
        else:
            empty_state("route", "실행 기록이 없습니다", "주문이 들어오면 실행 추적이 쌓입니다.")
    with tabs[2]:
        gw = get("/ops/gateway", {}) or {}
        if gw:
            reg = gw.get("registry", [])
            tools = [f'{pill(t.get("risk", "low"), {"high": "red", "medium": "amber"}.get(t.get("risk"), "gray"))} <b>{esc(t["tool"])}</b>'
                     f'<span class="text-muted">scope {esc(t.get("scopes", "") or "공개")} · 승인 {esc(t.get("approval", ""))} · {esc(t.get("description", "")[:40])}</span>'
                     for t in reg[:24]]
            att = gw.get("attestation") or {}
            html(f'''<div class="grid gap-3 lg:grid-cols-[1.5fr_1fr]">
              {card(f"Tool 레지스트리 — {len(reg)}개 · 주체별 분당 {esc(gw.get('per_min'))}회", rows(tools), "toolbox")}
              {card("서버 지문(Attestation)", " ".join(pill(k, "green" if v.get("status") == "trusted" else "red", "check" if v.get("status") == "trusted" else "xmark")
                                                       for k, v in att.items()) or "-", "fingerprint")}</div>''')
            if gw.get("security_events"):
                ev = [f'<span class="text-muted">{esc(e["ts"])}</span> <b>{esc(e["kind"])}</b> {esc(e.get("tool", ""))} · {esc(str(e.get("detail", ""))[:80])}'
                      for e in gw["security_events"][:8]]
                html(card("보안 이벤트", rows(ev), "triangle-exclamation", "border-berry/40"))
    with tabs[3]:
        data = get("/ops/a2a", {}) or {}
        cards = []
        for pid, info in (data.get("partners") or {}).items():
            c, trust = info.get("card") or {}, info.get("trust") or {}
            calls = [f'{esc(x.get("skill", ""))} {pill(x["status"], "green" if x["status"] == "completed" else "red")} 시도 {x.get("attempts", 1)} · '
                     f'버린 항목 <b>{esc(", ".join(x.get("dropped", [])) or "-")}</b>' for x in (info.get("calls") or [])[:5]]
            body = (f'{pill("서명된 Agent Card", "green", "certificate") if c else pill("연결 실패", "red")} '
                    f'서킷 {pill(BREAKER_KO.get(info["breaker"], info["breaker"]), "green" if info["breaker"] == "closed" else "red")}'
                    f'<div class="mt-1 text-[.78rem] text-muted">계약 {esc(trust.get("contract", ""))} · 보내는 항목: {esc(", ".join(trust.get("allowed_fields", [])))}</div>'
                    + (rows(calls) if calls else ""))
            cards.append(card(f'{esc(c.get("provider") or pid)} <span class="text-[.76rem] font-normal text-muted">{esc(c.get("name", ""))}</span>', body, "building"))
        html(f'<div class="grid gap-3 md:grid-cols-2">{"".join(cards)}</div>' if cards else "")
        with st.container(key="card-fault"):
            html(f'<h3 class="font-bold text-espresso">{icon("bolt", "mr-1.5 text-berry")}장애 주입(시연)</h3>'
                 '<p class="text-[.8rem] text-muted">운영자도 step-up(<code>ops:admin</code>) 없이는 못 합니다.</p>')
            with st.container(horizontal=True, vertical_alignment="bottom"):
                partner = st.selectbox("제휴사", ["daonbank", "mocafe"], format_func=lambda x: {"daonbank": "다온은행", "mocafe": "모카빈"}[x], width=180)
                mode = st.selectbox("장애", ["none", "error503", "slow", "bad_card", "tampered_card"], width=240,
                                    format_func=lambda x: {"none": "정상", "error503": "503 장애", "slow": "응답 지연", "bad_card": "카드 서명 깨짐",
                                                           "tampered_card": "카드 변조(받는 데이터 확대)"}[x])
                if st.button("적용 (ops:admin)", key="fault_apply", type="primary"):
                    r = api("POST", "/ops/a2a/fault", json={"partner": partner, "mode": mode})
                    if r.status_code == 403:
                        st.warning("403 insufficient_scope — 권한 상승 요청 후 다시 시도하세요")
                    else:
                        ss.flash = f"장애 주입: {mode}"
                        st.rerun()
                if st.button("권한 상승 요청 (ops:admin)", key="stepup_ops", icon=":material/key:"):
                    step_up()
            with st.container(horizontal=True):
                if st.button(f"전달 방식 전환 (현재 {data.get('mode') or 'stream'})", key="a2a_mode", icon=":material/swap_horiz:"):
                    nxt = {"stream": "poll", "poll": "webhook", "webhook": "stream"}[data.get("mode") or "stream"]
                    api("POST", "/ops/a2a/mode", json={"mode": nxt})
                    ss.flash = f"A2A 전달 방식: {nxt}"
                    st.rerun()
                if st.button("서킷 초기화", key="a2a_reset", icon=":material/restart_alt:"):
                    api("POST", "/ops/a2a/reset")
                    st.rerun()
    with tabs[4]:
        cm = get("/ops/commerce", {}) or {}
        left, right = st.columns([1.4, 1], gap="medium")
        with left:
            pays = [f'{icon("credit-card", "mt-1 text-caramel")}<span><b>{esc(p["payment_id"])}</b> · {p["amount"]:,}원 · {esc(p["customer_id"])}/{esc(p["shop_id"])} '
                    + (pill("환불됨", "red") if p.get("refunded") else "") + "</span>" for p in (cm.get("payments") or [])[:8]]
            refunds = [f'{icon("rotate-left", "mt-1 text-berry")}<span class="text-berry">{esc(r["refund_id"])} · {r["amount"]:,}원 — {esc(r["reason"][:70])}</span>'
                       for r in (cm.get("refunds") or [])[:5]]
            html(card(f'결제 {len(cm.get("payments", []))} · 발행 {len(cm.get("published", []))} · 환불 {len(cm.get("refunds", []))}', rows(pays + refunds), "cash-register"))
        with right, st.container(key="card-saga"):
            fault = (cm.get("faults") or {}).get("mode", "none")
            html(f'<h3 class="font-bold text-espresso">{icon("arrows-rotate", "mr-1.5 text-caramel")}saga 보상 시연</h3>'
                 f'<p class="text-[.8rem] text-muted">발행 장애를 주입하고 서명하면 환불이 자동 실행됩니다.</p>'
                 f'<div class="mt-1 text-sm">현재 장애 모드 {pill(fault, "red" if fault != "none" else "green")}</div>')
            with st.container(horizontal=True):
                if st.button("발행 장애 주입", key="pub_fault", type="primary", icon=":material/bolt:"):
                    api("POST", "/ops/commerce/fault", json={"mode": "publish_fail"})
                    ss.flash = "발행 장애 주입 — 서명된 리포트가 발행에 실패하면 자동 환불됩니다"
                    st.rerun()
                if st.button("장애 해제", key="pub_clear", icon=":material/healing:"):
                    api("POST", "/ops/commerce/fault", json={"mode": "none"})
                    st.rerun()
    with tabs[5]:
        costs = get("/ops/costs", {}) or {}
        if costs:
            kpis([("sack-dollar", "총 비용", f"${costs.get('total_usd', 0) or 0:.4f}"), ("receipt", "건당 평균", f"${costs.get('per_run_avg', 0) or 0:.4f}"),
                  ("piggy-bank", "캐시 절감", f"${costs.get('cache_saved_usd', 0) or 0:.4f}")])
            st.json({k: v for k, v in costs.items() if k in ("by_agent", "by_tier")})
    with tabs[6]:
        q = get("/ops/quality", {}) or {}
        rel = (q.get("report") or {}).get("release") or {}
        if rel:
            gates = [f'{icon("circle-check", "mt-1 text-leaf") if gv.get("pass") else icon("circle-xmark", "mt-1 text-berry")}<span><b>{esc(gname)}</b> '
                     f'<span class="text-muted">— {esc(str(gv.get("detail", ""))[:110])}</span></span>' for gname, gv in (rel.get("gates") or {}).items()]
            html(card(f'Release Gate {pill("배포 가능", "green") if rel.get("release") else pill("배포 보류", "red")}', rows(gates), "shield-halved"))
        else:
            empty_state("clipboard-question", "eval/report.json 이 아직 없습니다", "평가(python -m eval.run_eval)를 먼저 실행하세요.")
        fb = q.get("feedback") or {}
        if fb.get("count"):
            html(card("고객 피드백", f'{fb["count"]}건 · 긍정률 {esc(fb.get("positive"))} · 반려 {esc(fb.get("rejects"))}건', "comments"))
    with tabs[7]:
        lk = get("/ops/lake", {}) or {}
        if lk:
            layers = lk.get("layers") or {}
            kpis([("database", "원천 문서", str(layers.get("raw_files", "-"))), ("filter", "정제", str(layers.get("clean_docs", "-"))),
                  ("puzzle-piece", "청크", str(lk.get("chunks", "-"))), ("diagram-project", "그래프 엣지", str((lk.get("graph") or {}).get("edges", "-")))])
            with st.form("kg_form", border=False):
                with st.container(horizontal=True, vertical_alignment="bottom"):
                    question = st.text_input("관계 그래프에 물어보기(Text2Cypher)", placeholder="모카빈 가맹본부 폐점률은?")
                    asked = st.form_submit_button("질의", type="primary", icon=":material/hub:")
            if asked and question.strip():
                kg = api("POST", "/ops/kg", json={"question": question.strip()}).json()
                for r in kg.get("results", []):
                    body = f'<code class="cf-hash">{esc(r["cypher"][:140])}</code>' + rows([" · ".join(f"{esc(k)}={esc(v)}" for k, v in row.items()) for row in r["rows"][:5]])
                    html(card(f'{esc(r["intent"])} — {len(r["rows"])}행', body, "circle-nodes"))
            docs = lk.get("documents") or []
            tone = {"public": "green", "internal": "amber", "restricted": "red"}
            html(card(f'문서 {len(docs)}건 <span class="text-[.78rem] font-normal text-muted">(열람 등급: {esc(lk.get("max_class", ""))})</span>',
                      rows([f'{pill(d.get("class", ""), tone.get(d.get("class"), "gray"))}<span>{esc(d.get("title", ""))} · <span class="text-muted">{esc(d.get("category", ""))}</span></span>'
                            for d in docs[:14]]), "folder-tree"))
