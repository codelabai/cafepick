"""직원 콘솔 — 분석 라인(컨설턴트) · 품질감사 · 상담 큐 · 운영(추적·Gateway·A2A·커머스·비용·품질·Lake)."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, go, ss, step_up
from cf_shared import esc, html, pill, show_report, STATUS_TONE, vpill


def staff_nav() -> None:
    role = ss.user["role"]
    items = [("console", "분석 라인")]
    if role == "auditor":
        items.append(("auditq", "품질감사"))
    if role == "counselor":
        items.append(("tickets", "상담 연결"))
    if role == "ops":
        items += [("ops", "운영 콘솔")]
    cols = st.columns(len(items) + 4)
    for i, (key, label) in enumerate(items):
        with cols[i]:
            if st.button(label, key=f"snav_{key}", type="primary" if ss.page == key else "secondary"):
                go(key)
    with cols[-1]:
        if st.button("로그아웃", key="snav_out"):
            from cf_client import logout
            logout()
    if ss.flash:
        html(f'<div class="cf-flash">{esc(ss.flash)}</div>')
        ss.flash = None


LANES = [("pending_consultant", "서명 대기"), ("pending_audit", "품질감사"), ("published", "발행 완료"), ("refunded", "반려 · 환불")]


def console_page() -> None:
    """분석 라인 — 칸반. 컨설턴트는 자기 권역 것만 보인다(Gateway 가 걸러낸다)."""
    staff_nav()
    html('<div class="cf-wrap" style="padding-top:16px"><h2 style="font-size:1.4rem">분석 라인</h2>')
    if ss.rid:
        run_detail(ss.rid)
        html("</div>")
        return
    runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"]
    cols = st.columns(4)
    for i, (stkey, label) in enumerate(LANES):
        rows = [r for r in runs if r["status"] == stkey]
        if stkey == "refunded":
            rows += [r for r in runs if r["status"] in ("reject_failed", "publish_failed") and r not in rows]
        with cols[i]:
            html(f'<div class="cf-lane"><h5>{label} · {len(rows)}</h5></div>')
            for r in rows[:8]:
                badges = []
                if r.get("needs_audit"):
                    badges.append(pill("2차", "red"))
                if r.get("revisions"):
                    badges.append(pill(f"재작성 {r['revisions']}", "blue"))
                html(f'''<div class="cf-kcard"><div class="t">{esc(r.get("headline") or r["shop_id"])}</div>
                  <div style="font-size:.78rem;color:var(--muted)">{esc(r.get("customer", ""))} · {r["run_id"]}</div>
                  <div style="margin-top:5px">{vpill(r.get("verdict") or "-", r.get("score")) if r.get("verdict") else pill(r["status_label"], "gray")} {" ".join(badges)}</div></div>''')
                if st.button("열기", key=f"open_{r['run_id']}"):
                    go("console", rid=r["run_id"])
    html("</div>")


def run_detail(run_id: str) -> None:
    v = get(f"/runs/{run_id}")
    if not v:
        st.error("없는 실행")
        ss.rid = None
        return
    if st.button("← 라인으로"):
        go("console", rid=None)
    role = ss.user["role"]
    c1, c2 = st.columns([1.7, 1])
    with c1:
        if v.get("draft"):
            show_report(v["draft"], refs=v.get("refs"))
        else:
            st.info("리포트 초안이 아직 없습니다(분석 중)")
    with c2:
        html(f'''<div class="cf-card"><b>실행 정보</b><p style="font-size:.83rem;margin-top:6px">
          {run_id} · 고객 {esc(v.get("customer", ""))}({v.get("customer_id", "")})<br>
          상태 {pill(v["status_label"], STATUS_TONE.get(v["status"], "gray"))} · 재작성 {v.get("revisions", 0)}회<br>
          컨설턴트 {esc(v.get("consultant_name", ""))} · 비용 ${v.get("cost_usd", 0):.4f} · {v.get("ms", 0):.0f}ms</p></div>''')
        issues = v.get("issues") or []
        if issues:
            html('<div class="cf-card" style="margin-top:8px"><b>critic 검증 패널</b>')
            if not [i for i in issues if i["severity"] == "high"]:
                html('<div style="color:var(--green);font-size:.84rem;padding:4px 0">✓ 근거·고지·숫자·인젝션 검사 통과</div>')
            for i in issues:
                tone = "red" if i["severity"] == "high" else "amber"
                html(f'<div style="font-size:.82rem;padding:3px 0">{pill(i["severity"], tone)} {esc(i["message"])}'
                     f'{" <span style=color:var(--muted)>(사람 확인 필요)</span>" if not i["fixable"] else ""}</div>')
            html("</div>")
        hist = v.get("history", [])
        with st.expander("에이전트 히스토리"):
            for h in hist:
                html(f'<div style="font-size:.8rem;padding:2px 0"><b>{h["stage"]}</b> — {esc(h["text"][:120])}</div>')
        pending = v.get("pending") or {}
        stage = pending.get("stage")
        if stage == "consultant" and role == "consultant":
            html('<div class="cf-card" style="margin-top:8px;border-color:var(--caramel)"><b>컨설턴트 결정</b>'
                 '<p style="font-size:.78rem;color:var(--muted)">서명·반려 순간에만 60초짜리 발행 권한이 생기고, 서명한 리포트의 해시가 권한에 묶입니다. '
                 '반려하면 고객 결제 대금이 자동으로 전액 환불됩니다.</p></div>')
            comment = st.text_input("의견(반려·재작성 요청 시 사유)", key=f"cm_{run_id}")
            note = st.text_input("컨설턴트 의견 추가(선택 — 리포트에 실림)", key=f"nt_{run_id}")
            bcols = st.columns(2)
            audit_txt = "서명 → 품질감사 요청" if pending.get("needs_audit") else "서명하고 발행"
            with bcols[0]:
                if st.button(audit_txt, key=f"ap_{run_id}", type="primary"):
                    decide(run_id, {"action": "approve", "comment": comment, "edits": {"note": note} if note else None})
            with bcols[1]:
                if st.button("반려(전액 환불)", key=f"rj_{run_id}"):
                    decide(run_id, {"action": "reject", "comment": comment or "근거 보강 불가"})
            b2 = st.columns(2)
            with b2[0]:
                if st.button("재작성 요청", key=f"rv_{run_id}"):
                    decide(run_id, {"action": "revise", "comment": comment or "보강 후 다시"})
            with b2[1]:
                if note and st.button("의견 넣고 서명", key=f"ed_{run_id}"):
                    decide(run_id, {"action": "edit", "comment": comment, "edits": {"note": note}})
        elif stage == "audit" and role == "auditor":
            html('<div class="cf-card" style="margin-top:8px;border-color:var(--red)"><b>품질감사 2차 확인(제9조)</b></div>')
            comment = st.text_input("의견", key=f"acm_{run_id}")
            bcols = st.columns(2)
            with bcols[0]:
                if st.button("서명하고 발행", key=f"aap_{run_id}", type="primary"):
                    decide(run_id, {"action": "approve", "comment": comment})
            with bcols[1]:
                if st.button("반려(전액 환불)", key=f"arj_{run_id}"):
                    decide(run_id, {"action": "reject", "comment": comment or "2차 확인 기준 미달"})
        elif stage:
            html(f'<div class="cf-card" style="margin-top:8px"><p style="font-size:.84rem;color:var(--muted)">'
                 f'{"컨설턴트 서명" if stage == "consultant" else "품질감사"} 대기 중입니다 — 담당자만 결정할 수 있습니다.</p></div>')


def decide(run_id: str, body: dict) -> None:
    r = api("POST", f"/runs/{run_id}/decision", json={k: v for k, v in body.items() if v is not None})
    if r.status_code == 200:
        out = r.json()
        if out["status"] == "published":
            ss.flash = f"발행 완료 — 고객에게 리포트가 도착했습니다"
        elif out["status"] == "refunded":
            ss.flash = "반려 — 결제 대금이 자동으로 전액 환불됐습니다(약관 제2조)"
        elif out["status"] == "pending_audit":
            ss.flash = "품질감사 2차로 넘겼습니다"
        else:
            ss.flash = f"처리 완료 — {out.get('status_label', out['status'])}"
        go("console", rid=None)
    else:
        st.error(str(r.json().get("detail"))[:240])


def auditq_page() -> None:
    staff_nav()
    html('<div class="cf-wrap" style="padding-top:16px"><h2 style="font-size:1.4rem">품질감사 큐</h2>')
    if ss.rid:
        run_detail(ss.rid)
        html("</div>")
        return
    runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"]
    waiting = [r for r in runs if r["status"] == "pending_audit"]
    if not waiting:
        html('<div class="cf-card"><p style="color:var(--muted)">2차 확인 대기 중인 리포트가 없습니다</p></div>')
    for r in waiting:
        c1, c2 = st.columns([5, 1])
        with c1:
            html(f'<div class="cf-kcard"><div class="t">{esc(r.get("headline") or r["shop_id"])}</div>'
                 f'{vpill(r.get("verdict") or "-", r.get("score"))} · {esc(r.get("customer", ""))}</div>')
        with c2:
            if st.button("열기", key=f"aq_{r['run_id']}"):
                go("auditq", rid=r["run_id"])
    st.markdown("---")
    st.markdown("**감사 로그(step-up)** — `audit:read` 는 로그인에 없는 권한입니다")
    if st.button("권한 상승 요청(audit:read)"):
        step_up()
    aud = get("/audit")
    if aud:
        html(f'<div class="cf-card"><b>결정 기록 {len(aud["decisions"])}건 · 제3자 제공 {len(aud["sharing"])}건 · Gateway {len(aud["gateway"])}건</b></div>')
        for d in aud["decisions"][:12]:
            html(f'<div style="font-size:.8rem;padding:2px 0">{esc(d.get("ts", ""))} · {d["run_id"]} · {d.get("stage", "")}/{d.get("action", "")} by {esc(d.get("by", ""))} {esc(d.get("comment", "")[:60])}</div>')
    else:
        html('<div class="cf-card" style="border-color:var(--red)">403 insufficient_scope — 위의 권한 상승 요청으로 step-up 하세요</div>')
    html("</div>")


def tickets_page() -> None:
    staff_nav()
    html('<div class="cf-wrap" style="padding-top:16px"><h2 style="font-size:1.4rem">상담 연결 큐</h2>')
    data = get("/tickets", {"tickets": []}) or {"tickets": []}
    open_t = [t for t in data["tickets"] if t["status"] == "open"]
    if not open_t:
        html('<div class="cf-card"><p style="color:var(--muted)">열린 상담 티켓이 없습니다</p></div>')
    for t in data["tickets"]:
        with st.expander(f"#{t['id']} [{t['status']}] {esc(t.get('customer', ''))} — {esc(t['topic'])}", expanded=t["status"] == "open"):
            for h in t.get("transcript", []):
                html(f'<div style="font-size:.83rem;padding:1px 0">· {esc(h.get("q", ""))}</div>')
            if t["reports"]:
                html(f'<div style="font-size:.8rem;color:var(--muted)">고객 리포트(읽기 전용): {esc(t["reports"][0]["headline"])}</div>')
            if t["status"] == "open":
                memo = st.text_input("처리 메모", key=f"tm_{t['id']}")
                if st.button("처리 완료", key=f"tc_{t['id']}", type="primary"):
                    api("POST", f"/tickets/{t['id']}/close", json={"memo": memo})
                    st.rerun()
            elif t.get("memo"):
                html(f'<div style="font-size:.8rem;color:var(--green)">처리: {esc(t["memo"])} — {esc(t.get("handled_by", ""))}</div>')
    html("</div>")
