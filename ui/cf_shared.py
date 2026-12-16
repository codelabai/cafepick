"""공용 렌더 조각 — 디자인 자산 · 상단바/푸터 셸 · 배지 · 리포트 문서 HTML.

HTML 조각은 st.html 로 그린다(마크다운 해석을 거치지 않아 들여쓰기·특수문자가 깨지지 않는다).
위젯이 들어가야 하는 카드는 HTML 로 감싸지 말고 st.container(key=...) 로 만든 뒤 theme.css 에서 .st-key-<key> 로 꾸민다.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from cf_client import go, logout, ss

UI = Path(__file__).resolve().parent
WEB_FONTS = ("https://fonts.googleapis.com/css2?family=Nanum+Pen+Script&family=Nanum+Gothic+Coding:wght@400;700&display=swap",
             "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css")

# 분석 엔진(app/mcp/servers.py CAPTURE)이 아는 컨셉만 — 목록 밖 컨셉을 주문하면 손익 시뮬레이션이 실패한다
CONCEPTS = ["테이크아웃", "브런치 카페", "디저트 카페", "스페셜티 바"]
ZONES = ["도심", "서부", "동부", "경기", "인천"]

# Unsplash(무료 라이선스) 사진 ID — 상권·컨셉별 분위기 컷
IMG = {"login": "1554118811-1e0d58224f24", "signup": "1495474472287-4d71bcdd2085", "bento": "1514432324607-a09d9b4aefdd",
       "beans": "1511920170033-f8396924c348"}
DISTRICT_IMG = {"DG-101": "1493857671505-72967e2e2760", "DG-102": "1559925393-8be0ec4767c8", "DG-103": "1453614512568-c4024d13c247",
                "DG-104": "1521017432531-fbd92d768814", "DG-105": "1525610553991-2bede1a236e2", "DG-106": "1554118811-1e0d58224f24",
                "DG-107": "1600093463592-8e36ae95ef56", "DG-108": "1517248135467-4c7edcad34c4", "DG-109": "1445116572660-236099ec97a0",
                "DG-110": "1501339847302-ac426a4a7cbb", "DG-111": "1495474472287-4d71bcdd2085", "DG-112": "1509042239860-f550ce710b93"}
CONCEPT_IMG = {"테이크아웃": "1461023058943-07fcbe16d735", "브런치 카페": "1445116572660-236099ec97a0",
               "디저트 카페": "1509042239860-f550ce710b93", "스페셜티 바": "1442512595331-e89e73853f31"}


def unsplash(photo_id: str, w: int = 1200, h: int | None = None) -> str:
    return f"https://images.unsplash.com/photo-{photo_id}?auto=format&fit=crop&w={w}{f'&h={h}' if h else ''}&q=80"


def district_img(did: str, w: int = 800, h: int | None = 480) -> str:
    pool = list(DISTRICT_IMG.values())
    return unsplash(DISTRICT_IMG.get(did) or pool[sum(map(ord, did)) % len(pool)], w, h)


# 맨 위로 버튼(푸터의 data-totop) — Streamlit 은 window 가 아니라 stMain 이 스크롤하므로 가장 가까운 스크롤 컨테이너를 올린다.
# DOMPurify 가 onclick 속성을 지우므로 문서에 위임 리스너를 한 번만 심는다(세션마다 window 플래그로 중복 방지). 담긴 요소는 theme.css 가 숨긴다.
TOTOP_JS = """<script id="totop-js">(() => {
  if (window.__totop) return; window.__totop = true;
  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest && ev.target.closest("[data-totop]");
    if (!btn) return;
    ev.preventDefault();
    const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
    for (let n = btn.parentElement; n && n !== document.documentElement; n = n.parentElement) {
      const oy = getComputedStyle(n).overflowY;
      if ((oy === "auto" || oy === "scroll" || oy === "overlay") && n.scrollHeight > n.clientHeight + 1) { n.scrollTo({top: 0, behavior}); return; }
    }
    window.scrollTo({top: 0, behavior});
  });
})();</script>"""


def load_assets() -> None:
    """웹폰트·아이콘(@import) → 디자인 시스템(theme.css) → Tailwind 유틸리티 순. 스타일만 있는 st.html 은 화면 공간을 차지하지 않는다."""
    st.html("<style>" + "".join(f'@import url("{u}");' for u in WEB_FONTS) + "</style>")
    st.html(UI / "theme.css")
    st.html(UI / "tailwind.css")
    st.html(TOTOP_JS, unsafe_allow_javascript=True)


def totop() -> str:
    """푸터의 맨 위로 버튼 — 꾸밈은 theme.css 의 .cf-top, 동작은 TOTOP_JS."""
    return ('<button type="button" class="cf-top" data-totop aria-label="맨 위로 이동" title="맨 위로"><span class="cf-top-cup" aria-hidden="true"><i class="fa-solid fa-mug-hot"></i></span><span class="cf-top-tx"><b>맨 위로</b><small>Top · Refill</small></span></button>')


def esc(x) -> str:
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def html(x: str, width="stretch") -> None:
    st.html(x, width=width)


def icon(name: str, extra: str = "") -> str:
    return f'<i class="fa-solid fa-{name} {extra}"></i>'


TONE_CLS = {"green": "bg-leaf-soft text-leaf", "amber": "bg-honey-soft text-honey", "red": "bg-berry-soft text-berry",
            "blue": "bg-sky-soft text-sky", "gray": "bg-foam text-muted", "dark": "bg-espresso text-white",
            "caramel": "bg-caramel/15 text-caramel-dark", "glass": "bg-white/15 text-white backdrop-blur"}


def pill(text: str, tone: str = "gray", ic: str = "") -> str:
    return f'<span class="cf-pill {TONE_CLS.get(tone, TONE_CLS["gray"])}">{icon(ic) if ic else ""}{esc(text)}</span>'


VERDICT_TONE = {"창업 추천": "green", "조건부 추천": "amber", "창업 비추천": "red", "추천": "green", "조건부": "amber", "비추천": "red"}
STATUS_TONE = {"running": "blue", "paid": "blue", "pending_consultant": "amber", "pending_audit": "amber", "published": "green",
               "refunded": "red", "reject_failed": "red", "failed": "red", "rejected": "red", "publish_failed": "red", "expired": "red",
               "archived": "gray"}
TREND_TONE = {"상승": "green", "유지": "gray", "하락": "red"}
TREND_ICON = {"상승": "arrow-trend-up", "유지": "minus", "하락": "arrow-trend-down"}
DENSITY_TONE = {"낮음": "green", "보통": "gray", "높음": "amber", "과밀": "red"}


def vpill(verdict_label: str, score=None) -> str:
    return pill(f"{verdict_label} {score}점" if score is not None else verdict_label, VERDICT_TONE.get(verdict_label, "gray"))


def kdate(iso: str) -> str:
    return f"{iso[:4]}년 {int(iso[5:7])}월 {int(iso[8:10])}일" if len(iso) >= 10 else iso


def cup(score) -> str:
    """점수만큼 커피가 차오르는 잔 — 리포트 점수 시각화."""
    pct = max(6, min(100, int(score or 0)))
    return f'<div class="cf-cup" title="{pct}점"><div class="glass"><i style="--fill:{pct}%"></i></div></div>'


# ======================================================================= 셸: 상단바 · 알림 · 페이지 머리 · 푸터
CUSTOMER_NAV = [("explore", "상권 탐색", ":material/storefront:"), ("reports", "내 리포트", ":material/description:"),
                ("chat", "물어보기", ":material/forum:"), ("mypage", "마이페이지", ":material/person:")]
NAV_ALIAS = {"shop": "explore", "progress": "reports"}


def staff_nav_items(role: str) -> list[tuple[str, str, str]]:
    line = [("console", "분석 라인", ":material/view_kanban:")]
    if role == "ops":                       # 운영자는 운영 콘솔(대시보드 · 밤사이 주문 처리)이 첫 화면
        return [("ops", "운영 콘솔", ":material/monitoring:")] + line
    return line + {"auditor": [("auditq", "품질감사", ":material/verified:")], "counselor": [("tickets", "상담 연결", ":material/support_agent:")]}.get(role, [])


def home_page() -> str:
    if not ss.user:
        return "landing"
    return {"customer": "explore", "ops": "ops"}.get(ss.user["role"], "console")


def topbar() -> None:
    """전 페이지 공통 상단바. HTML 앵커는 Streamlit 액션을 못 부르므로 이동은 전부 버튼으로 한다."""
    u = ss.user
    with st.container(key="cf-topbar", horizontal=True, vertical_alignment="center"):
        if st.button("cafepick", key="logo", type="tertiary", icon=":material/local_cafe:"):
            go(home_page(), district=None)
        if not u:
            if ss.page == "landing":
                html('<nav class="cf-navlinks flex items-center gap-1 pl-4">'
                     '<a href="#features">서비스</a><a href="#how">이용 방법</a><a href="#concepts">컨셉 분석</a>'
                     '<a href="#pricing">요금</a><a href="#faq">FAQ</a></nav>', width="content")
            st.space("stretch")
            if st.button("로그인", key="top_login", type="tertiary", icon=":material/login:"):
                go("login")
            if st.button("무료로 시작하기", key="top_signup", type="primary"):
                go("signup")
            return
        items = CUSTOMER_NAV if u["role"] == "customer" else staff_nav_items(u["role"])
        active = NAV_ALIAS.get(ss.page, ss.page)
        with st.container(key="cf-nav", horizontal=True, vertical_alignment="center", gap=None):
            for key, label, ic in items:
                if st.button(label, key=f"nav_{key}", icon=ic, type="primary" if active == key else "tertiary"):
                    go(key, rid=None, district=None)
        st.space("stretch")
        initial = esc((u.get("name") or "?")[:1])
        html(f'''<div class="cf-hide-sm flex items-center gap-2.5">
          <span class="flex h-9 w-9 items-center justify-center rounded-full bg-espresso font-bold text-white">{initial}</span>
          <span class="leading-tight"><b class="block text-sm text-espresso">{esc(u["name"])}</b>
          <span class="text-[.72rem] text-muted">{esc(u.get("title") or "고객")}</span></span></div>''', width="content")
        if st.button("로그아웃", key="nav_out", type="tertiary", icon=":material/logout:"):
            logout()


def flash() -> None:
    if ss.flash:
        html(f'<div class="flex items-center gap-3 rounded-2xl border border-leaf/30 bg-leaf-soft px-4 py-3 text-sm font-semibold text-leaf">'
             f'{icon("circle-check")}<span>{esc(ss.flash)}</span></div>')
        ss.flash = None


def page_head(eyebrow: str, title: str, desc: str = "", aside: str = "") -> None:
    html(f'''<div class="flex flex-col gap-4 pb-2 md:flex-row md:items-end md:justify-between">
      <div><div class="cf-eyebrow">{eyebrow}</div>
        <h1 class="cf-title mt-1.5 text-[1.7rem] md:text-[2.1rem]">{title}</h1>
        {f'<p class="mt-2 max-w-2xl text-[.93rem] text-muted">{desc}</p>' if desc else ""}</div>
      {f'<div class="flex flex-wrap gap-2">{aside}</div>' if aside else ""}</div>''')


def empty_state(ic: str, title: str, desc: str) -> None:
    html(f'''<div class="cf-card flex flex-col items-center gap-2 py-10 text-center">
      <span class="flex h-14 w-14 items-center justify-center rounded-full bg-foam text-xl text-caramel">{icon(ic)}</span>
      <b class="text-espresso">{title}</b><p class="max-w-md text-sm text-muted">{desc}</p></div>''')


def footer() -> None:
    html(f'''<footer class="bg-espresso text-[#b7a892]">
      <div class="mx-auto grid max-w-site gap-10 px-5 pb-8 pt-14 md:grid-cols-2 md:px-10 lg:grid-cols-[1.5fr_1fr_1fr_1fr]">
        <div><div class="flex items-center gap-2 font-serif text-xl font-black text-white">
            <span class="flex h-8 w-8 items-center justify-center rounded-lg bg-caramel text-sm">{icon("mug-hot")}</span>cafepick</div>
          <p class="mt-4 text-[.83rem] leading-7">AI 에이전트가 수집·분석하고, 인증 창업 컨설턴트가 서명하는 카페 창업 상권 분석 플랫폼.
            모든 수치는 추정치이며 수익을 보장하지 않습니다.</p>
          <p class="mt-3 text-[.75rem] text-[#8d7f6c]">교육용 가상 서비스 · LG CNS AI캠퍼스 MCP Agentic 프로젝트</p></div>
        <div><h5 class="mb-4 text-sm font-bold text-[#f0e4d2]">서비스</h5>
          <ul class="space-y-2 text-[.83rem]"><li>상권 탐색</li><li>심화 리포트</li><li>프랜차이즈 비교</li><li>창업자금 견적</li></ul></div>
        <div><h5 class="mb-4 text-sm font-bold text-[#f0e4d2]">신뢰 장치</h5>
          <ul class="space-y-2 text-[.83rem]"><li>{icon("signature", "mr-1.5 text-caramel-light")}컨설턴트 서명 후 발행</li>
            <li>{icon("rotate-left", "mr-1.5 text-caramel-light")}반려 시 전액 환불</li><li>{icon("user-shield", "mr-1.5 text-caramel-light")}개인정보 최소 제공</li>
            <li>{icon("shield-halved", "mr-1.5 text-caramel-light")}Release Gate 8관문</li></ul></div>
        <div><h5 class="mb-4 text-sm font-bold text-[#f0e4d2]">제휴</h5>
          <ul class="space-y-2 text-[.83rem]"><li>{icon("building-columns", "mr-1.5 text-caramel-light")}다온은행 — 창업자금 견적</li>
            <li>{icon("store", "mr-1.5 text-caramel-light")}모카빈 — 가맹 견적</li></ul></div>
      </div>
      <div class="border-t border-white/10"><div class="mx-auto flex max-w-site flex-wrap items-center justify-between gap-2 px-5 py-5 text-[.75rem] md:px-10">
        <span>© 2027 cafepick by 카페픽(가상) · 교육용 데이터이며 실제 상권·점포가 아닙니다</span>
        <span>OAuth 2.1 + PKCE · MCP × 7 · LangGraph · Photos by Unsplash</span>{totop()}</div></div>
    </footer>''')


# ======================================================================= 리포트 문서
SEC_TITLE = {"summary": "분석 요약", "market": "상권 분석", "simulation": "손익 시뮬레이션 · 초기 투자비", "survey": "점포 실사 보고서",
             "seller": "중개사 설명(중개사 주장)", "cost": "제휴사 견적", "fit": "나에게 맞는지", "condition": "계약 전에 꼭 확인할 조건",
             "ask": "임대인·중개사에게 물어볼 질문", "note": "컨설턴트 의견"}


def cite(text: str, ref_ids: list[str], refs: dict) -> str:
    """본문의 [근거ID] 를 출처 툴팁이 달린 배지로 바꾼다."""
    out = esc(text)
    for r in ref_ids:
        meta = refs.get(r) or {}
        tip = esc(" · ".join(x for x in (meta.get("source", ""), meta.get("title", "")) if x))
        out = out.replace(f"[{esc(r)}]", f'<span class="ref" title="{tip}">[{esc(r)}]</span>')
    return out


def report_html(d: dict, refs: dict | None = None, signed_by: str = "", audited_by: str = "") -> str:
    refs = refs or d.get("refs") or {}
    vd = d.get("verdict", {})
    label, score = vd.get("label", vd.get("verdict", "")), vd.get("score")
    out = [f'''<article class="cf-doc">
      <div class="flex flex-col gap-4 border-b border-line pb-5 sm:flex-row sm:items-center sm:justify-between">
        <div><div class="cf-eyebrow">CAFEPICK 심화 리포트 · {esc(d.get("shop_id", ""))}</div>
          <h2 class="cf-title mt-1.5 text-xl md:text-2xl">{esc(d.get("headline", ""))}</h2>
          <div class="mt-2 flex flex-wrap items-center gap-2 text-[.78rem] text-muted">
            <span>{icon("calendar", "mr-1")}분석 기준일 {kdate(d.get("as_of", ""))}</span>
            <span>{icon("mug-saucer", "mr-1")}컨셉 {esc(d.get("concept", ""))}</span>{vpill(label, score)}</div></div>
        {f'<div class="flex items-center gap-3">{cup(score)}<div class="leading-none"><b class="font-serif text-4xl font-black text-espresso">{score}</b><span class="text-sm text-muted">점</span></div></div>' if score is not None else ""}
      </div>''']
    sim = d.get("simulation") or {}
    if sim.get("bep_cups"):
        profit = sim.get("monthly_profit", 0)
        tone = "text-leaf" if profit >= 0 else "text-berry"
        out.append(f'''<div class="mt-5 grid gap-3 sm:grid-cols-3">
          <div class="cf-kpi"><span class="cf-kpi-label">예상 판매 / 손익분기 (하루)</span><b class="cf-kpi-value">{sim.get("daily_cups")}잔 / {sim.get("bep_cups")}잔</b></div>
          <div class="cf-kpi"><span class="cf-kpi-label">추정 월매출</span><b class="cf-kpi-value">{sim.get("monthly_sales", 0):,}만 원</b></div>
          <div class="cf-kpi"><span class="cf-kpi-label">추정 월손익</span><b class="cf-kpi-value {tone}">{"+" if profit >= 0 else ""}{profit:,}만 원</b></div>
        </div>''')
    used: list[str] = []
    for key, lines in (d.get("sections") or {}).items():
        if not lines:
            continue
        out.append(f'<h4 class="sec">{SEC_TITLE.get(key, key)}</h4>')
        for ln in lines:
            cls = "ln" + (" ext" if ln.get("external") else "") + (" cond" if ln.get("kind") == "condition" else "")
            used += [r for r in ln.get("refs", []) if r not in used]
            out.append(f'<div class="{cls}">{cite(ln["text"], ln.get("refs", []), refs)}</div>')
    if used and refs:
        items = "".join(f'<li class="py-0.5"><span class="ref">[{esc(r)}]</span> {esc((refs.get(r) or {}).get("source", ""))} — '
                        f'{esc((refs.get(r) or {}).get("title", ""))}</li>' for r in used if r in refs)
        out.append(f'<details class="mt-5 rounded-xl bg-cream px-4 py-3 text-[.8rem] text-muted"><summary class="font-semibold text-bean">'
                   f'{icon("book-open", "mr-1.5")}근거 출처 {len(used)}건 보기</summary><ul class="mt-2">{items}</ul></details>')
    out.append(f'<p class="mt-5 text-[.76rem] leading-6 text-muted">{esc(d.get("disclaimer", ""))}</p>')
    sign_bits = []
    if signed_by or d.get("edited_by"):
        sign_bits.append(f'{icon("signature", "mr-1 text-caramel")}인증 창업 컨설턴트 <b class="text-espresso">{esc(signed_by or d.get("edited_by"))}</b> 서명')
    if audited_by:
        sign_bits.append(f'{icon("shield-halved", "mr-1 text-caramel")}품질감사 <b class="text-espresso">{esc(audited_by)}</b> 2차 확인')
    if d.get("report_hash"):
        sign_bits.append(f'{icon("fingerprint", "mr-1 text-caramel")}리포트 지문 <span class="cf-hash">{esc(d["report_hash"][:24])}…</span>')
    if sign_bits:
        out.append('<div class="mt-5 flex flex-wrap gap-x-6 gap-y-2 border-t border-line pt-4 text-[.8rem] text-muted">'
                   + "".join(f"<span>{b}</span>" for b in sign_bits) + "</div>")
    out.append("</article>")
    return "".join(out)


def show_report(d: dict, refs: dict | None = None, signed_by: str = "", audited_by: str = "") -> None:
    html(report_html(d, refs, signed_by, audited_by))
