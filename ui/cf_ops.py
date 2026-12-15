"""운영 콘솔 — 대시보드 · 실행 추적 · Gateway/보안 · A2A 제휴사 · 커머스 saga · 비용 · 품질 · Lake/그래프."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, ss, step_up
from cf_shared import esc, html, pill
from cf_staff import staff_nav


def ops_page() -> None:
    staff_nav()
    html('<div class="cf-wrap" style="padding-top:16px"><h2 style="font-size:1.4rem">운영 콘솔</h2>')
    tabs = st.tabs(["대시보드", "실행 추적", "Gateway · 보안", "A2A 제휴사", "커머스 · saga", "비용", "품질 · Release Gate", "Lake · 관계 그래프"])
    with tabs[0]:
        ov = get("/ops/overview", {}) or {}
        cols = st.columns(4)
        kpis = [("오늘 분석", f"{ov.get('runs', 0)}건"), ("평균 생성", f"{ov.get('p50_ms', 0):.0f}ms"),
                ("건당 비용", f"${(ov.get('cost') or {}).get('per_run_avg', 0):.4f}"), ("Gateway 거부", f"{(ov.get('gateway') or {}).get('denied', 0)}건")]
        for i, (label, val) in enumerate(kpis):
            with cols[i]:
                html(f'<div class="cf-kpi"><span>{label}</span><b>{val}</b></div>')
        c1, c2 = st.columns(2)
        with c1:
            html(f'<div class="cf-card" style="margin-top:10px"><b>상태별</b><p style="font-size:.85rem">'
                 + " · ".join(f"{k} {v}" for k, v in (ov.get("by_status") or {}).items()) + "</p></div>")
            html(f'<div class="cf-card" style="margin-top:8px"><b>밤사이 주문 처리(작업자)</b><p style="font-size:.83rem">'
                 f'기준일 {ov.get("last_jobs") or "-"} · worker {ov.get("worker")}<br>'
                 + "<br>".join(f"{j.get('customer_id', '')} → {j.get('shop_id', '')}: {j.get('status', j.get('error', ''))}" for j in (ov.get("jobs") or []))
                 + "</p></div>")
        with c2:
            persistence = ov.get("persistence") or {}
            ledger_backend = "Postgres " + str(persistence.get("database", "")) if persistence.get("postgres") else "로컬 SQLite+JSONL"
            redis_backend = "Redis" if (persistence.get("redis") or {}).get("backend") == "redis" else "메모리"
            graph_backend = "Neo4j" if (persistence.get("neo4j") or {}).get("backend") == "neo4j" else "인메모리"
            backend = f"원장 {ledger_backend} · 캐시/세션 {redis_backend} · 그래프 {graph_backend}"
            html(f'<div class="cf-card" style="margin-top:10px"><b>커머스 · 원장 저장소</b><p style="font-size:.85rem">'
                 f'결제 {(ov.get("commerce") or {}).get("payments", 0)}건 · 발행 {(ov.get("commerce") or {}).get("published", 0)}건 · '
                 f'환불 {(ov.get("commerce") or {}).get("refunds", 0)}건<br>GMV {(ov.get("commerce") or {}).get("gmv", 0):,}원 · '
                 f'환불액 {(ov.get("commerce") or {}).get("refunded_won", 0):,}원<br>저장소: {esc(backend)}</p></div>')
            a2a = ov.get("a2a") or {}
            state_ko = {"closed": "정상", "open": "차단", "half_open": "시험"}
            html(f'<div class="cf-card" style="margin-top:8px"><b>A2A 서킷</b><p style="font-size:.85rem">'
                 + " · ".join(f"{pid} {state_ko.get(v['breaker'], v['breaker'])}(호출 {v['calls']}·실패 {v['failures']})" for pid, v in a2a.items()) + "</p></div>")
    with tabs[1]:
        g = get("/ops/graph", {}) or {}
        if g:
            html('<div class="cf-card"><b>에이전트 흐름도(LangGraph)</b><p style="font-size:.82rem;color:var(--muted)">'
                 + " → ".join(g.get("nodes", [])) + "</p></div>")
            st.code(g.get("mermaid", ""), language="text")
        runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"][:8]
        sel = st.selectbox("실행 선택", [r["run_id"] for r in runs] or ["-"])
        if sel != "-" and st.button("추적 보기"):
            tr = get(f"/runs/{sel}/trace", {}) or {}
            st.json(tr.get("tree") or {})
    with tabs[2]:
        gw = get("/ops/gateway", {}) or {}
        if gw:
            html(f'<div class="cf-card"><b>Tool 레지스트리</b> — {len(gw.get("registry", []))}개 Tool · 주체별 분당 {gw.get("per_min")}회</div>')
            for t in gw.get("registry", [])[:24]:
                risk = pill(t.get("risk", "low"), {"high": "red", "medium": "amber"}.get(t.get("risk"), "gray"))
                html(f'<div style="font-size:.79rem;padding:2px 0">{risk} <b>{esc(t["tool"])}</b> — scope {esc(t.get("scopes", "") or "공개")} · 승인 {esc(t.get("approval", ""))} · {esc(t.get("description", "")[:40])}</div>')
            att = gw.get("attestation") or {}
            html('<div class="cf-card" style="margin-top:8px"><b>서버 지문(Attestation)</b><p style="font-size:.82rem">'
                 + " · ".join(f"{k} {'✓' if v.get('status') == 'trusted' else '✗'}" for k, v in att.items()) + "</p></div>")
            if gw.get("security_events"):
                html('<div class="cf-card" style="margin-top:8px;border-color:var(--red)"><b>보안 이벤트</b>')
                for ev in gw["security_events"][:8]:
                    html(f'<div style="font-size:.8rem">{ev["ts"]} · {esc(ev["kind"])} · {esc(ev.get("tool", ""))} · {esc(str(ev.get("detail", ""))[:80])}</div>')
                html("</div>")
    with tabs[3]:
        data = get("/ops/a2a", {}) or {}
        for pid, info in (data.get("partners") or {}).items():
            card = info.get("card") or {}
            trust = info.get("trust") or {}
            html(f'''<div class="cf-card" style="margin-bottom:8px"><b>{esc(card.get("provider") or pid)}</b> <span style="font-size:.78rem;color:var(--muted)">{esc(card.get("name", ""))}</span>
              {pill("서명된 Agent Card", "green") if card else pill("연결 실패", "red")} · 서킷 {pill({"closed": "정상", "open": "차단", "half_open": "시험"}.get(info["breaker"], info["breaker"]), "green" if info["breaker"] == "closed" else "red")}
              <p style="font-size:.8rem;color:var(--muted);margin-top:5px">계약 {esc(trust.get("contract", ""))} · 보내는 항목: {esc(", ".join(trust.get("allowed_fields", [])))}</p></div>''')
            calls = info.get("calls") or []
            if calls:
                for x in calls[:5]:
                    dropped = ", ".join(x.get("dropped", [])) or "-"
                    html(f'<div style="font-size:.79rem;padding:1px 0">· {x.get("skill", "")} — {pill(x["status"], "green" if x["status"] == "completed" else "red")} '
                         f'시도 {x.get("attempts", 1)} · 버린 항목: <b>{esc(dropped)}</b></div>')
        st.markdown("**장애 주입(시연)** — 운영자도 step-up(`ops:admin`) 없이는 못 합니다")
        c1, c2, c3 = st.columns([1.2, 1.2, 2])
        with c1:
            partner = st.selectbox("제휴사", ["daonbank", "mocafe"], format_func=lambda x: {"daonbank": "다온은행", "mocafe": "모카빈"}[x])
        with c2:
            mode = st.selectbox("장애", ["none", "error503", "slow", "bad_card", "tampered_card"],
                                format_func=lambda x: {"none": "정상", "error503": "503 장애", "slow": "응답 지연", "bad_card": "카드 서명 깨짐",
                                                       "tampered_card": "카드 변조(받는 데이터 확대)"}[x])
        with c3:
            if st.button("적용 (ops:admin)"):
                r = api("POST", "/ops/a2a/fault", json={"partner": partner, "mode": mode})
                if r.status_code == 403:
                    st.warning("403 insufficient_scope — 아래 step-up 후 다시 시도하세요")
                else:
                    ss.flash = f"장애 주입: {mode}"
                    st.rerun()
            if st.button("권한 상승 요청 (ops:admin)"):
                step_up()
        c4, c5 = st.columns(2)
        with c4:
            if st.button("전달 방식 전환(stream/poll/webhook)"):
                cur = (data.get("mode") or "stream")
                nxt = {"stream": "poll", "poll": "webhook", "webhook": "stream"}[cur]
                api("POST", "/ops/a2a/mode", json={"mode": nxt})
                ss.flash = f"A2A 전달 방식: {nxt}"
                st.rerun()
        with c5:
            if st.button("서킷 초기화"):
                api("POST", "/ops/a2a/reset")
                st.rerun()
    with tabs[4]:
        cm = get("/ops/commerce", {}) or {}
        c1, c2 = st.columns(2)
        with c1:
            html(f'<div class="cf-card"><b>결제 {len(cm.get("payments", []))} · 발행 {len(cm.get("published", []))} · 환불 {len(cm.get("refunds", []))}</b></div>')
            for p in (cm.get("payments") or [])[:8]:
                html(f'<div style="font-size:.8rem;padding:2px 0">💳 {p["payment_id"]} · {p["amount"]:,}원 · {p["customer_id"]}/{p["shop_id"]} '
                     + ("<span style='color:var(--red)'>환불됨</span>" if p.get("refunded") else "") + "</div>")
            for r in (cm.get("refunds") or [])[:5]:
                html(f'<div style="font-size:.8rem;color:var(--red)">↩ {r["refund_id"]} · {r["amount"]:,}원 — {esc(r["reason"][:70])}</div>')
        with c2:
            st.markdown("**saga 보상 시연** — 발행 장애를 주입하고 서명하면 환불이 자동 실행됩니다")
            fault = (cm.get("faults") or {}).get("mode", "none")
            html(f'<div class="cf-card">현재 장애 모드: {pill(fault, "red" if fault != "none" else "green")}</div>')
            if st.button("발행 장애 주입(publish_fail)"):
                api("POST", "/ops/commerce/fault", json={"mode": "publish_fail"})
                ss.flash = "발행 장애 주입 — 서명된 리포트가 발행에 실패하면 자동 환불됩니다"
                st.rerun()
            if st.button("장애 해제"):
                api("POST", "/ops/commerce/fault", json={"mode": "none"})
                st.rerun()
    with tabs[5]:
        costs = get("/ops/costs", {}) or {}
        if costs:
            cols = st.columns(3)
            for i, (label, key) in enumerate((("총 비용", "total_usd"), ("건당 평균", "per_run_avg"), ("캐시 절감", "cache_saved_usd"))):
                with cols[i]:
                    html(f'<div class="cf-kpi"><span>{label}</span><b>${costs.get(key, 0) or 0:.4f}</b></div>')
            st.json({k: v for k, v in costs.items() if k in ("by_agent", "by_tier")})
    with tabs[6]:
        q = get("/ops/quality", {}) or {}
        rep = q.get("report") or {}
        rel = rep.get("release") or {}
        if rel:
            html(f'<div class="cf-card"><b>Release Gate</b> — {"✅ 배포 가능" if rel.get("release") else "❌ 배포 보류"}</div>')
            for gname, gv in (rel.get("gates") or {}).items():
                html(f'<div style="font-size:.85rem;padding:3px 0">{"✅" if gv.get("pass") else "❌"} <b>{esc(gname)}</b> — {esc(str(gv.get("detail", ""))[:110])}</div>')
        else:
            html('<div class="cf-card"><p style="color:var(--muted)">eval/report.json 이 아직 없습니다 — 평가를 먼저 실행하세요</p></div>')
        fb = q.get("feedback") or {}
        if fb.get("count"):
            html(f'<div class="cf-card" style="margin-top:8px"><b>고객 피드백</b> — {fb["count"]}건 · 긍정률 {fb.get("positive")} · 반려 {fb.get("rejects")}건</div>')
    with tabs[7]:
        lk = get("/ops/lake", {}) or {}
        if lk:
            layers = lk.get("layers") or {}
            cols = st.columns(4)
            for i, (label, val) in enumerate((("원천 문서", layers.get("raw")), ("정제", layers.get("clean")), ("청크", lk.get("chunks")),
                                              ("그래프 엣지", (lk.get("graph") or {}).get("edges")))):
                with cols[i]:
                    html(f'<div class="cf-kpi"><span>{label}</span><b>{val if val is not None else "-"}</b></div>')
            question = st.text_input("관계 그래프에 물어보기(Text2Cypher)", placeholder="모카빈 가맹본부 폐점률은?")
            if question and st.button("질의"):
                kg = api("POST", "/ops/kg", json={"question": question}).json()
                for r in kg.get("results", []):
                    html(f'<div class="cf-card" style="font-size:.83rem"><b>{esc(r["intent"])}</b> — {len(r["rows"])}행<br>'
                         f'<code style="font-size:.74rem">{esc(r["cypher"][:140])}</code></div>')
                    for row in r["rows"][:5]:
                        html(f'<div style="font-size:.8rem;padding:1px 0">· {" · ".join(f"{k}={v}" for k, v in row.items())}</div>')
            docs = lk.get("documents") or []
            html(f'<div class="cf-card" style="margin-top:8px"><b>문서 {len(docs)}건(열람 등급: {esc(lk.get("max_class", ""))})</b></div>')
            for d in docs[:14]:
                tone = {"public": "green", "internal": "amber", "restricted": "red"}.get(d.get("class"), "gray")
                html(f'<div style="font-size:.8rem;padding:1px 0">{pill(d.get("class", ""), tone)} {esc(d.get("title", ""))} · {esc(d.get("category", ""))}</div>')
    html("</div>")
