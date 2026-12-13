"""고객 앱 페이지 — 상권 탐색 · 점포 상세/주문 · 진행 · 내 리포트 · 물어보기 · 마이페이지."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, go, public, ss
from cf_shared import esc, html, kdate, pill, show_report, STATUS_TONE


def app_nav(items: list[tuple[str, str]]) -> None:
    cols = st.columns(len(items) + 3)
    for i, (key, label) in enumerate(items):
        with cols[i]:
            if st.button(label, key=f"nav_{key}", type="primary" if ss.page == key else "secondary"):
                go(key)
    with cols[-1]:
        if st.button("로그아웃", key="nav_out"):
            from cf_client import logout
            logout()
    if ss.flash:
        html(f'<div class="cf-flash">{esc(ss.flash)}</div>')
        ss.flash = None


CUSTOMER_NAV = [("explore", "상권 탐색"), ("reports", "내 리포트"), ("chat", "물어보기"), ("mypage", "마이")]


def shop_card_html(v: dict) -> str:
    cert = pill("카픽 인증", "green") if v.get("certified") else ""
    return f'''<div class="cf-card cf-shop">
      <div class="dist">{esc(v.get("district_name", ""))} · {esc(v.get("zone", ""))} 권역 {cert}</div>
      <div class="ttl">{v["id"]} · {v["floor"]}층 {v["pyeong"]}평 <span style="font-size:.8rem;color:var(--muted)">현재 {esc(v["current_use"])}</span></div>
      <div class="meta">밀도 {esc(v.get("density", ""))} · 트렌드 {esc(v.get("trend", ""))} · 추천 컨셉 {esc(v.get("concept_fit", ""))}</div>
      <div class="price-row"><div><b>{v["deposit"]:,}만</b><span>보증금</span></div><div><b>{v["rent"]:,}만</b><span>월세</span></div>
      <div><b>{v["keymoney"]:,}만</b><span>권리금</span></div></div></div>'''


def explore_page() -> None:
    app_nav(CUSTOMER_NAV)
    data = public("/districts", {"items": []}) or {"items": []}
    html('<div class="cf-wrap" style="padding-top:18px"><div class="cf-sec-head" style="text-align:left;margin-bottom:16px">'
         '<h2 style="font-size:1.5rem">상권 탐색</h2><p>유동인구·밀도·트렌드가 공개된 상권입니다. 점포를 골라 심화 리포트를 주문하세요.</p></div></div>')
    q = st.text_input("상권·점포 검색", placeholder="예: 광교, 을지로, 테이크아웃", label_visibility="collapsed")
    rows = data["items"]
    if q:
        rows = [d for d in rows if q in d["name"] or q in d["type"]]
    trend_tone = {"성장": "green", "유지": "gray", "하락": "red"}
    density_tone = {"낮음": "green", "보통": "gray", "높음": "amber", "과밀": "red"}
    for d in rows:
        with st.expander(f"{d['name']} — {d['type']} · 평일 유동 {d['weekday_flow']:,}명 · 점포 {d['shops']}곳", expanded=False):
            html(f'''<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
              {pill("트렌드 " + d["trend"], trend_tone.get(d["trend"], "gray"))}{pill("밀도 " + d["density"], density_tone.get(d["density"], "gray"))}
              {pill("피크 " + d["peak"], "blue")}{pill(d["main_segment"], "gray")}{pill(f"공실률 {d['vacancy_pct']}%", "gray")}</div>
              <div style="font-size:.85rem;color:var(--muted)">주말 유동 {d["weekend_flow"]:,}명 · 카페 {d["cafe_count"]}곳(반경 300m) · 평균 임대료 평당 {d["rent_per_pyeong"]}만 원</div>''')
            shops_in = public(f"/districts/{d['id']}", {}).get("shops", [])
            cols = st.columns(min(3, max(1, len(shops_in))))
            for i, v in enumerate(shops_in):
                with cols[i % len(cols)]:
                    html(shop_card_html(v))
                    if st.button("상세 · 리포트 주문", key=f"sh_{v['id']}"):
                        go("shop", shop=v["id"])


def shop_page() -> None:
    app_nav(CUSTOMER_NAV)
    if not ss.shop:
        go("explore")
    v = public(f"/shops/{ss.shop}")
    if not v:
        st.error("없는 점포")
        return
    html('<div class="cf-wrap" style="padding-top:18px">')
    c1, c2 = st.columns([1.6, 1])
    with c1:
        html(f'''<div class="cf-sec-head" style="text-align:left;margin-bottom:12px">
          <h2 style="font-size:1.5rem">{v["id"]} — {esc(v["district_name"])} {v["floor"]}층 {v["pyeong"]}평</h2>
          <p>{esc(v["district_name"])} {esc(v.get("zone", ""))} 권역 · 현재 {esc(v["current_use"])} · {esc(v["seller_type"])} · 중개사 {esc(v["agent"])}</p></div>''')
        html(f'''<div class="cf-grid c3" style="margin-bottom:10px">
          <div class="cf-kpi"><span>보증금</span><b>{v["deposit"]:,}만 원</b></div>
          <div class="cf-kpi"><span>월세</span><b>{v["rent"]:,}만 원</b></div>
          <div class="cf-kpi"><span>권리금</span><b>{v["keymoney"]:,}만 원</b></div></div>''')
        html(f'''<div class="cf-card"><b style="font-size:.88rem">매물 조건</b>
          <p style="font-size:.85rem;margin-top:6px">인테리어 {esc(v["interior"])} · 가시성 {esc(v["visibility"])} · 주차 {esc(v["parking"])} · 등록일 {kdate(v["listed_at"])}</p>
          <p style="font-size:.85rem">상권 밀도 <b>{esc(v.get("density", ""))}</b> · 트렌드 <b>{esc(v.get("trend", ""))}</b> · 추천 컨셉 {esc(v["concept_fit"])}</p></div>''')
        sv = v.get("survey_summary") or {}
        if sv.get("exists"):
            note = " · 판독 불가 페이지 있음(원본 확인 조건)" if sv.get("review_pages") else ""
            html(f'<div class="cf-flash">실사 보고서 등록됨({kdate(sv.get("surveyed_at", ""))} 실사){note} — 심화 리포트에서 판독 결과를 확인할 수 있습니다.</div>')
        else:
            html('<div class="cf-card" style="border-color:var(--red)">실사 보고서가 등록되지 않은 점포입니다 — 분석 주문이 불가합니다.</div>')
    with c2:
        html('''<div class="cf-price" style="max-width:100%"><div class="tag">심화 리포트</div>
          <div class="amount" style="font-size:2rem">49,000<small> 원</small></div>
          <p style="font-size:.82rem;color:var(--muted)">상권 분석 · 손익 시뮬레이션 · 실사 판독 · 컨설턴트 서명 리포트</p></div>''')
        st.markdown("**중개사 설명** — *중개사 주장이며 데이터와 다를 수 있습니다*")
        html(f'<div class="cf-card" style="background:#faf5ec"><p style="font-size:.87rem;line-height:1.7">{esc(v.get("description", ""))}</p></div>')
        with st.form("order_form"):
            concepts = ["테이크아웃", "브런치 카페", "디저트 카페", "스터디 카페"]
            concept = st.selectbox("창업 컨셉", concepts, index=concepts.index(v["concept_fit"]) if v["concept_fit"] in concepts else 0)
            st.markdown("**제휴사 견적 동의(선택)** — 계약상 항목만 전송되고 내역은 마이페이지에서 공개됩니다")
            c_loan = st.checkbox("다온은행 창업자금 대출 견적 — 대출 희망액·기간·신용등급 구간")
            c_fr = st.checkbox("모카빈 가맹 견적 — 평수·컨셉·권역")
            agree = st.checkbox("심화 리포트 이용 약관에 동의합니다 — 분석 반려·발행 실패 시 전액 환불, 발행 후 환불 불가(제2조)")
            pay = st.form_submit_button("49,000원 결제하고 분석 시작", type="primary")
        if pay:
            consents = (["loan"] if c_loan else []) + (["franchise"] if c_fr else [])
            r = api("POST", "/orders", json={"shop_id": ss.shop, "concept": concept, "consents": consents, "agree": agree})
            if r.status_code == 200:
                out = r.json()
                go("progress", rid=out["run_id"])
            else:
                st.error(str(r.json().get("detail"))[:220])
    html("</div>")


def progress_page() -> None:
    """주문 직후 진행 — 분석이 끝나 서명 대기가 되면 안내로."""
    app_nav(CUSTOMER_NAV)
    v = get(f"/runs/{ss.rid}")
    html('<div class="cf-wrap" style="max-width:720px;padding-top:18px">')
    if not v:
        st.info("분석을 준비하고 있습니다…")
        html("</div>")
        return
    html(f'<h2 style="font-size:1.35rem">심화 리포트 분석 — {esc(v.get("headline") or ss.rid)}</h2>')
    hist = v.get("history", [])
    done_stages = [h["stage"] for h in hist]
    steps = ["plan", "surveyor", "analyst", "financier", "partner", "judge", "writer", "critic", "sign"]
    for stname in steps:
        done = stname in done_stages
        mark = "✅" if done else "⏳"
        label = {"plan": "접수·계획", "surveyor": "실사 보고서 판독", "analyst": "상권·유동·트렌드 분석", "financier": "손익 시뮬레이션",
                 "partner": "제휴사 견적(A2A)", "judge": "분석 기준표 계산", "writer": "리포트 작성", "critic": "근거·고지 검증",
                 "sign": "컨설턴트 서명"}.get(stname, stname)
        html(f'<div style="padding:3px 0;font-size:.9rem;color:{"var(--ink)" if done else "var(--muted)"}">{mark} {label}</div>')
    status = v["status"]
    if status in ("pending_consultant", "pending_audit"):
        html('''<div class="cf-flash">AI 분석이 끝났습니다. 이제 <b>창업 컨설턴트가 검토·서명</b>합니다.
          서명이 끝나면 내 리포트에 도착합니다 — 컨설턴트가 반려하면 결제 대금은 자동으로 전액 환불됩니다.</div>''')
    elif status == "published":
        html('<div class="cf-flash">리포트가 발행됐습니다!</div>')
        if st.button("리포트 보기", type="primary"):
            go("reports")
    elif status in ("refunded", "reject_failed"):
        html('<div class="cf-card" style="border-color:var(--red)"><b>분석이 반려되어 결제 대금이 전액 환불됐습니다(약관 제2조).</b></div>')
    if st.button("새로고침"):
        st.rerun()
    st.caption("분석 엔진: LangGraph 병렬 에이전트 — 실사 판독 · 상권 분석 · 손익 시뮬레이션 · 제휴 견적이 동시에 진행됩니다")
    html("</div>")


def reports_page() -> None:
    app_nav(CUSTOMER_NAV)
    data = get("/my/reports", {"reports": []}) or {"reports": []}
    runs = get("/my/runs", {"runs": []}) or {"runs": []}
    html('<div class="cf-wrap" style="padding-top:18px"><h2 style="font-size:1.5rem">내 리포트</h2>')
    running = [r for r in runs["runs"] if r["status"] in ("running", "pending_consultant", "pending_audit")]
    if running:
        html('<h4 style="font-size:.95rem;color:var(--muted)">진행 중</h4>')
        for r in running:
            c1, c2 = st.columns([5, 1.4])
            with c1:
                html(f'<div class="cf-card" style="padding:12px 16px"><b>{esc(r.get("headline") or r["shop_id"])}</b> '
                     f'{pill(r["status_label"], STATUS_TONE.get(r["status"], "gray"))}</div>')
            with c2:
                if st.button("진행 보기", key=f"prog_{r['run_id']}"):
                    go("progress", rid=r["run_id"])
    if not data["reports"]:
        html('<div class="cf-card" style="margin-top:10px"><p style="color:var(--muted)">아직 발행된 리포트가 없습니다. '
             '상권 탐색에서 점포를 골라 심화 리포트를 주문해 보세요 — 컨설턴트 서명 전에는 고객에게 보이지 않습니다.</p></div>')
    for rep in data["reports"]:
        d = rep["report"]
        with st.expander(f"{rep['published_at'][:10]} 발행 — {d.get('headline', '')}", expanded=True):
            show_report(d, signed_by=rep.get("signed_by", ""), audited_by=rep.get("audited_by", ""))
            cols = st.columns([1, 1, 5])
            with cols[0]:
                if st.button("👍 도움됐어요", key=f"up_{rep['run_id']}"):
                    api("POST", "/feedback", json={"run_id": rep["run_id"], "score": 1.0})
                    st.toast("피드백 감사합니다")
            with cols[1]:
                if st.button("👎 아쉬워요", key=f"dn_{rep['run_id']}"):
                    api("POST", "/feedback", json={"run_id": rep["run_id"], "score": 0.0})
                    st.toast("피드백 감사합니다 — 더 정확해지는 데 씁니다")
    html("</div>")


def chat_page() -> None:
    app_nav(CUSTOMER_NAV)
    html('<div class="cf-wrap" style="max-width:760px;padding-top:18px"><h2 style="font-size:1.5rem">물어보기</h2>')
    if not ss.chat:
        html('<p style="font-size:.88rem;color:var(--muted)">내 리포트·점포·상권·프랜차이즈를 물어보세요. 공개 근거가 있는 것만 답하고, '
             '수익 보장·원가·남의 정보는 답하지 않습니다.</p>')
        chips = ["모카빈 가맹본부 폐점률은?", "폐점률 낮은 프랜차이즈 추천해줘", "브런치 카페에 맞는 점포 있어?", "창업 점수는 어떻게 계산해?", "상담원 연결해 주세요"]
        cols = st.columns(len(chips))
        for i, c in enumerate(chips):
            with cols[i]:
                if st.button(c, key=f"chip{i}"):
                    ss.chat.append(("user", c))
                    r = api("POST", "/chat", json={"question": c})
                    ss.chat.append(("ai", r.json() if r.status_code == 200 else {"lines": [{"text": "오류가 났습니다", "refs": []}]}))
                    st.rerun()
    for role, msg in ss.chat:
        if role == "user":
            html(f'<div class="cf-chatline me"><div class="cf-bubble">{esc(msg)}</div></div>')
        else:
            body = ""
            for l in msg.get("lines", []):
                txt = esc(l["text"])
                for r in l.get("refs", []):
                    txt = txt.replace(f"[{r}]", f'<span class="ref">[{r}]</span>')
                body += f"<div style='margin:4px 0'>{txt}</div>"
            note = (f"<div style='font-size:.72rem;color:var(--muted);margin-top:6px'>{esc(msg.get('note', ''))} · {msg.get('route', '')}"
                    f"{' · 캐시' if msg.get('cached') else ''}</div>")
            ticket = f"<div style='font-size:.76rem;color:var(--green)'>상담 티켓 #{msg['ticket']} 접수 — 매니저가 확인합니다</div>" if msg.get("ticket") else ""
            html(f'<div class="cf-chatline ai"><div class="cf-bubble">{body}{note}{ticket}</div></div>')
    with st.form("chat_form", clear_on_submit=True):
        q = st.text_input("질문", label_visibility="collapsed", placeholder="질문을 입력하세요…")
        sent = st.form_submit_button("보내기", type="primary")
    if sent and q.strip():
        ss.chat.append(("user", q.strip()))
        r = api("POST", "/chat", json={"question": q.strip()})
        ss.chat.append(("ai", r.json() if r.status_code == 200 else {"lines": [{"text": "오류가 났습니다", "refs": []}]}))
        st.rerun()
    html("</div>")


def mypage() -> None:
    app_nav(CUSTOMER_NAV)
    me = get("/me", {}) or {}
    html('<div class="cf-wrap" style="padding-top:18px"><h2 style="font-size:1.5rem">마이페이지</h2>')
    c1, c2 = st.columns(2)
    with c1:
        html(f'''<div class="cf-card"><b>내 정보</b><p style="font-size:.87rem;margin-top:8px">
          {esc(me.get("name", ""))} · {esc(me.get("customer_id", ""))}<br>
          창업 예산 {(me.get("budget") or 0):,}만 원 · 희망 컨셉 {esc(me.get("concept") or "-")}<br>
          카페 경력 {esc(me.get("cafe_exp") or "-")} · 신용등급 구간 {esc(me.get("credit_band") or "-")}<br>
          희망 권역 {esc(", ".join(me.get("hope_zones") or []) or "-")}</p></div>''')
        pays = get("/my/payments", {"items": []}) or {"items": []}
        html('<div class="cf-card" style="margin-top:10px"><b>결제·환불 내역</b>')
        if not pays["items"]:
            html('<p style="font-size:.85rem;color:var(--muted)">결제 내역이 없습니다</p>')
        for p in pays["items"]:
            rf = p.get("refund")
            state = pill("환불 완료", "red") if rf else pill("결제 완료", "green")
            html(f'<div style="font-size:.84rem;padding:6px 0;border-bottom:1px dashed var(--foam)">{state} {p["amount"]:,}원 · {p["shop_id"]} · {p["at"][:16].replace("T", " ")}'
                 + (f'<br><span style="color:var(--red);font-size:.78rem">환불 사유: {esc(rf.get("reason", ""))}</span>' if rf else "") + "</div>")
        html("</div>")
    with c2:
        html('<div class="cf-card"><b>개인정보 제3자 제공 내역</b><p style="font-size:.8rem;color:var(--muted)">동의한 견적만, 계약상 항목만. 값은 기록하지 않고 항목 이름만 남깁니다.</p>')
        sharing = get("/my/sharing", {"items": []}) or {"items": []}
        if not sharing["items"]:
            html('<p style="font-size:.85rem;color:var(--muted)">제공 내역이 없습니다</p>')
        for it in sharing["items"]:
            html(f'''<div style="font-size:.83rem;padding:6px 0;border-bottom:1px dashed var(--foam)">
              <b>{esc(it["provider"])}</b> — {esc(it["purpose"])} · {pill(it["status"], "green" if it["status"] == "completed" else "gray")}<br>
              <span style="color:var(--muted)">보낸 항목: {esc(", ".join(it["fields"]))}</span></div>''')
        html("</div>")
        if ss.oauth:
            with st.expander("로그인 보안 흐름(OAuth 2.1 + PKCE + OIDC)"):
                for label, txt in ss.oauth["steps"]:
                    html(f'<div style="font-size:.82rem;padding:2px 0"><b>{label}</b> — {esc(txt)}</div>')
                html(f'<div style="font-size:.78rem;color:var(--muted)">scope: {esc(ss.oauth["scope"])}</div>')
    html("</div>")
