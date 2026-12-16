"""직원 콘솔 — 분석 라인(컨설턴트) · 품질감사 · 상담 큐. 운영 콘솔은 cf_ops.py."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, go, ss, stepup_form
from cf_shared import STATUS_TONE, empty_state, esc, html, icon, page_head, pill, show_report, vpill

# 레인 = 상태 묶음. 모든 상태가 어느 레인엔가 보여야 한다 — 예전엔 '실패'·'분석 중' 레인이 없어 장애 건이 화면에서 사라졌다(2026-12-16)
LANES = [(("running", "paid"), "분석 중", "hourglass-half", "text-sky"),
         (("pending_consultant",), "서명 대기", "signature", "text-honey"), (("pending_audit",), "품질감사", "shield-halved", "text-berry"),
         (("published",), "발행 완료", "circle-check", "text-leaf"),
         (("refunded", "reject_failed", "publish_failed", "failed", "rejected", "expired"), "반려 · 실패", "rotate-left", "text-muted")]
NODE_KO = {"plan": "접수·계획", "surveyor": "실사 보고서 판독", "analyst": "상권·유동·트렌드 분석", "financier": "손익 시뮬레이션",
           "partner": "제휴사 견적(A2A)", "judge": "분석 기준표 계산", "writer": "리포트 작성", "critic": "근거·고지 검증",
           "consultant": "컨설턴트 결정", "edit": "컨설턴트 수정", "audit": "품질감사", "publish": "발행", "refund": "환불"}


def kcard_html(r: dict) -> str:
    badges = (pill("2차", "red") if r.get("needs_audit") else "") + (pill(f"재작성 {r['revisions']}", "blue") if r.get("revisions") else "")
    verdict = vpill(r["verdict"], r.get("score")) if r.get("verdict") else pill(r["status_label"], STATUS_TONE.get(r["status"], "gray"))
    title = r.get("headline") or " · ".join(x for x in (r.get("district_name"), r["shop_id"]) if x)
    return f'''<div class="text-[.88rem] font-bold leading-snug text-espresso">{esc(title)}</div>
      <div class="mt-1 text-[.74rem] text-muted">{icon("user", "mr-1")}{esc(r.get("customer", ""))} · <span class="cf-hash">{esc(r["run_id"])}</span></div>
      <div class="mt-2 flex flex-wrap gap-1">{verdict}{badges}</div>'''


def console_page() -> None:
    """분석 라인 — 칸반. 컨설턴트는 자기 권역 것만 보인다(Gateway 가 걸러낸다)."""
    if ss.rid:
        run_detail(ss.rid, "console")
        return
    runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"]
    page_head("ANALYSIS LINE", "분석 라인", "AI 초안이 서명을 기다립니다. 카드를 열어 근거를 검토하고 서명·재작성·반려를 결정하세요.",
              pill(f"전체 {len(runs)}건", "caramel", "layer-group"))
    lanes = st.columns(len(LANES), gap="small")
    for col, (group, label, ic, tone) in zip(lanes, LANES):
        rows = [r for r in runs if r["status"] in group]
        with col, st.container(key=f"lane-{group[0]}"):
            html(f'<div class="flex items-center justify-between px-1 pb-1"><b class="text-[.84rem] text-bean">{icon(ic, "mr-1.5 " + tone)}{label}</b>'
                 f'<span class="rounded-full bg-paper px-2 text-[.74rem] font-bold text-muted">{len(rows)}</span></div>')
            if not rows:
                html('<div class="rounded-xl border border-dashed border-latte py-6 text-center text-[.78rem] text-muted">비어 있음</div>')
            for r in rows[:8]:
                with st.container(key=f"kc-{r['run_id']}"):
                    html(kcard_html(r))
                    if st.button("열기", key=f"open_{r['run_id']}", type="tertiary", icon=":material/open_in_new:"):
                        go("console", rid=r["run_id"])


def run_detail(run_id: str, back: str) -> None:
    v = get(f"/runs/{run_id}")
    if not v:
        st.error("없는 실행입니다")
        ss.rid = None
        return
    if st.button("라인으로", key="back_line", type="tertiary", icon=":material/arrow_back:"):
        go(back, rid=None)
    page_head(f"RUN · {esc(run_id)}", esc(v.get("headline") or run_id), aside=pill(v["status_label"], STATUS_TONE.get(v["status"], "gray")))
    role = ss.user["role"]
    main, side = st.columns([1.7, 1], gap="large")
    with main:
        if v.get("draft"):
            show_report(v["draft"], refs=v.get("refs"))
        elif v["status"] == "failed":
            why = [e["text"] for e in v.get("log") or [] if e.get("stage") in ("error", "refund")]
            st.error("분석이 끝나지 못했습니다" + (" — " + " · ".join(why) if why else ""), icon=":material/error:")
        else:
            st.info("리포트 초안이 아직 없습니다(분석 중)")
    with side:
        info = [("user", "고객", f'{esc(v.get("customer", ""))} ({esc(v.get("customer_id", ""))})'), ("user-tie", "컨설턴트", esc(v.get("consultant_name", "") or "-")),
                ("pen", "재작성", f'{v.get("revisions", 0)}회'), ("coins", "비용", f'${v.get("cost_usd", 0):.4f}'), ("stopwatch", "소요", f'{v.get("ms", 0):.0f}ms')]
        rows = "".join(f'<li class="cf-row"><span class="w-5 text-caramel">{icon(ic)}</span><span class="w-16 text-muted">{lb}</span><b class="text-espresso">{val}</b></li>'
                       for ic, lb, val in info)
        html(f'<div class="cf-card"><h3 class="font-bold text-espresso">실행 정보</h3><ul class="mt-2">{rows}</ul></div>')
        issues = v.get("issues") or []
        if issues:
            ok = "" if any(i["severity"] == "high" for i in issues) else f'<div class="py-1 text-sm text-leaf">{icon("circle-check", "mr-1")}근거·고지·숫자·인젝션 검사 통과</div>'
            lines = "".join(f'<li class="cf-row">{pill(i["severity"], "red" if i["severity"] == "high" else "amber")}<span>{esc(i["message"])}'
                            f'{"" if i["fixable"] else " <span class=text-muted>(사람 확인 필요)</span>"}</span></li>' for i in issues)
            html(f'<div class="cf-card"><h3 class="font-bold text-espresso">{icon("list-check", "mr-1.5 text-caramel")}critic 검증 패널</h3>{ok}<ul class="mt-1">{lines}</ul></div>')
        with st.expander("에이전트 히스토리", icon=":material/history:"):
            hist = "".join(f'<li class="cf-row"><b class="w-28 flex-none text-espresso">{esc(NODE_KO.get(h["stage"], h["stage"]))}</b>'
                           f'<span class="text-muted">{esc(h["text"][:140])}</span></li>' for h in v.get("history", []))
            html(f"<ul class='text-[.8rem]'>{hist}</ul>")
        pending = v.get("pending") or {}
        stage = pending.get("stage")
        if stage == "consultant" and role == "consultant":
            with st.container(key="card-decide"):
                html(f'''<h3 class="font-bold text-espresso">{icon("signature", "mr-1.5 text-caramel")}컨설턴트 결정</h3>
                  <p class="mt-1 text-[.78rem] leading-6 text-muted">서명·반려 순간에만 60초짜리 발행 권한이 생기고, 서명한 리포트의 해시가 권한에 묶입니다.
                  반려하면 고객 결제 대금이 자동으로 전액 환불됩니다.</p>''')
                comment = st.text_input("의견(반려·재작성 요청 시 사유)", key=f"cm_{run_id}")
                note = st.text_input("컨설턴트 의견 추가(선택 — 리포트에 실림)", key=f"nt_{run_id}")
                audit_txt = "서명 → 품질감사 요청" if pending.get("needs_audit") else "서명하고 발행"
                if st.button(audit_txt, key=f"ap_{run_id}", type="primary", width="stretch", icon=":material/draw:"):
                    decide(run_id, {"action": "approve", "comment": comment, "edits": {"note": note} if note else None}, back)
                with st.container(horizontal=True):
                    if st.button("재작성 요청", key=f"rv_{run_id}", icon=":material/edit_note:"):
                        decide(run_id, {"action": "revise", "comment": comment or "보강 후 다시"}, back)
                    if st.button("반려(전액 환불)", key=f"rj_{run_id}", icon=":material/block:"):
                        decide(run_id, {"action": "reject", "comment": comment or "근거 보강 불가"}, back)
                if note and st.button("의견 넣고 서명", key=f"ed_{run_id}", type="tertiary", icon=":material/rate_review:"):
                    decide(run_id, {"action": "edit", "comment": comment, "edits": {"note": note}}, back)
        elif stage == "audit" and role == "auditor":
            with st.container(key="card-decide"):
                html(f'<h3 class="font-bold text-espresso">{icon("shield-halved", "mr-1.5 text-berry")}품질감사 2차 확인(제9조)</h3>'
                     '<p class="mt-1 text-[.78rem] text-muted">비추천·과밀·판독 불가 판정을 한 번 더 확인합니다.</p>')
                comment = st.text_input("의견", key=f"acm_{run_id}")
                with st.container(horizontal=True):
                    if st.button("서명하고 발행", key=f"aap_{run_id}", type="primary", icon=":material/verified:"):
                        decide(run_id, {"action": "approve", "comment": comment}, back)
                    if st.button("반려(전액 환불)", key=f"arj_{run_id}", icon=":material/block:"):
                        decide(run_id, {"action": "reject", "comment": comment or "2차 확인 기준 미달"}, back)
        elif stage:
            html(f'<div class="cf-card text-sm text-muted">{icon("lock", "mr-1.5")}{"컨설턴트 서명" if stage == "consultant" else "품질감사"} 대기 중입니다 — 담당자만 결정할 수 있습니다.</div>')


def decide(run_id: str, body: dict, back: str = "console") -> None:
    r = api("POST", f"/runs/{run_id}/decision", json={k: v for k, v in body.items() if v is not None})
    if r.status_code != 200:
        st.error(str(r.json().get("detail"))[:240])
        return
    out = r.json()
    ss.flash = {"published": "발행 완료 — 고객에게 리포트가 도착했습니다",
                "refunded": "반려 — 결제 대금이 자동으로 전액 환불됐습니다(약관 제2조)",
                "pending_audit": "품질감사 2차로 넘겼습니다"}.get(out["status"], f"처리 완료 — {out.get('status_label', out['status'])}")
    go(back, rid=None)


AUTH_EVENT = {"login": "로그인", "step_up": "권한 상승", "login_failed": "로그인 실패", "login_locked": "잠금 중 시도", "login_wrong_entry": "다른 입구"}


def auditq_page() -> None:
    if ss.rid:
        run_detail(ss.rid, "auditq")
        return
    runs = (get("/runs", {"runs": []}) or {"runs": []})["runs"]
    waiting = [r for r in runs if r["status"] == "pending_audit"]
    page_head("QUALITY AUDIT", "품질감사 큐", "비추천·과밀·판독 불가 판정은 발행 전에 품질감사가 한 번 더 확인합니다.", pill(f"대기 {len(waiting)}건", "red", "shield-halved"))
    if not waiting:
        empty_state("shield-halved", "2차 확인 대기 중인 리포트가 없습니다", "새 요청이 오면 이곳에 표시됩니다.")
    for r in waiting:
        with st.container(key=f"acct-aq-{r['run_id']}", horizontal=True, vertical_alignment="center"):
            html(f'<div>{kcard_html(r)}</div>')
            if st.button("열기", key=f"aq_{r['run_id']}", type="primary", icon=":material/open_in_new:"):
                go("auditq", rid=r["run_id"])
    with st.container(key="card-auditlog"):
        html(f'''<div class="flex flex-wrap items-center justify-between gap-2"><h3 class="font-bold text-espresso">{icon("book", "mr-1.5 text-caramel")}감사 로그</h3>
          {pill("step-up 필요: audit:read", "amber", "key")}</div>
          <p class="text-[.8rem] text-muted"><code>audit:read</code> 는 로그인 토큰에 없는 권한입니다 — 필요할 때만 권한을 올려 새 토큰을 받습니다.</p>''')
        aud = get("/audit")
        if aud:
            rows = "".join(f'<li class="cf-row text-[.8rem]"><span class="w-36 flex-none text-muted">{esc(d.get("ts", ""))}</span><span><b>{esc(d["run_id"])}</b> · '
                           f'{esc(d.get("stage", ""))}/{esc(d.get("action", ""))} by {esc(d.get("by", ""))} <span class="text-muted">{esc(d.get("comment", "")[:60])}</span></span></li>'
                           for d in aud["decisions"][:12])
            auth = aud.get("auth", [])
            rows += "".join(f'<li class="cf-row text-[.8rem]"><span class="w-36 flex-none text-muted">{esc(a.get("ts", ""))}</span><span><b>{esc(a["user"])}</b> · '
                            f'{esc(AUTH_EVENT.get(a["event"], a["event"]))} <span class="text-muted">{esc(a.get("client", ""))} {esc(a.get("scope", ""))}</span></span></li>'
                            for a in auth[:12])
            html(f'''<div class="flex flex-wrap gap-2">{pill(f"결정 기록 {len(aud['decisions'])}건", "caramel")}{pill(f"제3자 제공 {len(aud['sharing'])}건", "blue")}
              {pill(f"Gateway {len(aud['gateway'])}건", "gray")}{pill(f"로그인 · 권한 상승 기록 {len(auth)}건", "caramel")}</div><ul class="mt-2">{rows}</ul>''')
        else:
            html(f'<div class="rounded-xl bg-berry-soft px-4 py-2.5 text-sm text-berry">{icon("ban", "mr-1.5")}403 insufficient_scope — 권한 상승 요청으로 step-up 하세요</div>')
            stepup_form("audit:read", "audit")


def tickets_page() -> None:
    data = get("/tickets", {"tickets": []}) or {"tickets": []}
    open_t = [t for t in data["tickets"] if t["status"] == "open"]
    page_head("SUPPORT", "상담 연결 큐", "AI 챗에서 상담원 연결을 요청한 고객입니다. 리포트는 읽기 전용으로만 볼 수 있습니다.",
              pill(f"열림 {len(open_t)}건", "amber", "headset") + pill(f"전체 {len(data['tickets'])}건", "gray"))
    if not open_t:
        empty_state("headset", "열린 상담 티켓이 없습니다", "고객이 AI 챗에서 상담원 연결을 요청하면 이곳에 표시됩니다.")
    for t in data["tickets"]:
        with st.expander(f"#{t['id']} [{t['status']}] {t.get('customer', '')} — {t['topic']}", expanded=t["status"] == "open",
                         icon=":material/support_agent:"):
            lines = "".join(f'<li class="cf-row text-[.84rem]">{icon("comment", "mt-1 text-caramel")}<span>{esc(h.get("q", ""))}</span></li>' for h in t.get("transcript", []))
            rep = (f'<div class="mt-2 rounded-xl bg-cream px-3 py-2 text-[.8rem] text-muted">{icon("file-lines", "mr-1")}고객 리포트(읽기 전용): '
                   f'{esc(t["reports"][0]["headline"])}</div>' if t["reports"] else "")
            html(f"<ul>{lines}</ul>{rep}")
            if t["status"] == "open":
                memo = st.text_input("처리 메모", key=f"tm_{t['id']}")
                if st.button("처리 완료", key=f"tc_{t['id']}", type="primary", icon=":material/task_alt:"):
                    api("POST", f"/tickets/{t['id']}/close", json={"memo": memo})
                    ss.flash = f"상담 티켓 #{t['id']} 처리 완료"
                    st.rerun()
            elif t.get("memo"):
                html(f'<div class="text-[.8rem] text-leaf">{icon("circle-check", "mr-1")}처리: {esc(t["memo"])} — {esc(t.get("handled_by", ""))}</div>')
