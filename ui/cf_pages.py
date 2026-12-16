"""고객 앱 페이지 — 상권 탐색(목록→상권 상세) · 점포 상세/주문 · 진행 · 내 리포트 · 물어보기 · 마이페이지."""
from __future__ import annotations

import streamlit as st

from cf_client import api, get, go, public, ss
from cf_shared import (CONCEPT_IMG, CONCEPTS, DENSITY_TONE, STATUS_TONE, TREND_ICON, TREND_TONE, ZONES, cite, district_img, empty_state, esc,
                       html, icon, kdate, page_head, pill, show_report, unsplash)

SORTS = {"평일 유동인구 많은 순": lambda d: -d["weekday_flow"], "평당 임대료 낮은 순": lambda d: d["rent_per_pyeong"],
         "카페 밀도 낮은 순": lambda d: d["cafe_count"], "공실률 낮은 순": lambda d: d["vacancy_pct"]}
RUNNING = ("running", "paid")
IN_PROGRESS = ("running", "paid", "pending_consultant", "pending_audit")
STEPS = [("plan", "접수·계획", "clipboard-list"), ("surveyor", "실사 보고서 판독", "magnifying-glass-chart"),
         ("analyst", "상권·유동·트렌드 분석", "chart-area"), ("financier", "손익 시뮬레이션", "calculator"),
         ("partner", "제휴사 견적(A2A)", "handshake"), ("judge", "분석 기준표 계산", "scale-balanced"),
         ("writer", "리포트 작성", "pen-nib"), ("critic", "근거·고지 검증", "list-check"), ("sign", "컨설턴트 서명", "signature")]


def grid(items: list, n: int = 3):
    """items 를 n 열 격자로 — 모바일에서는 Streamlit 이 열을 세로로 쌓는다."""
    for i in range(0, len(items), n):
        for col, item in zip(st.columns(n, gap="medium"), items[i:i + n]):
            yield col, item


def stat(label: str, value: str) -> str:
    return f'<div><div class="text-[.7rem] font-semibold text-muted">{label}</div><div class="mt-0.5 font-bold text-espresso">{value}</div></div>'


# ======================================================================= 상권 탐색
def district_card_html(d: dict) -> str:
    return f'''<div class="relative h-44 overflow-hidden">
        <img src="{district_img(d["id"], 720, 400)}" alt="{esc(d["name"])}" class="h-full w-full object-cover" loading="lazy">
        <div class="absolute inset-0 bg-gradient-to-t from-black/70 via-black/10 to-transparent"></div>
        <div class="absolute left-3 top-3 flex gap-1.5">{pill(d["type"], "glass")}{pill(d["zone"] + " 권역", "glass")}</div>
        <div class="absolute bottom-3 left-4 right-4 flex items-end justify-between text-white">
          <h3 class="font-serif text-xl font-bold text-white">{esc(d["name"])}</h3>
          {pill("트렌드 " + d["trend"], TREND_TONE.get(d["trend"], "gray"), TREND_ICON.get(d["trend"], "minus"))}</div></div>
      <div class="px-5 pb-3 pt-4">
        <div class="grid grid-cols-3 gap-2 border-b border-dashed border-line pb-3">
          {stat("평일 유동", f'{d["weekday_flow"]:,}')}{stat("주말 유동", f'{d["weekend_flow"]:,}')}{stat("평당 임대료", f'{d["rent_per_pyeong"]}만')}</div>
        <div class="mt-3 flex flex-wrap items-center gap-1.5 text-[.78rem] text-muted">
          {pill("밀도 " + d["density"], DENSITY_TONE.get(d["density"], "gray"))}
          <span>{icon("mug-saucer", "mr-1")}카페 {d["cafe_count"]}곳</span><span>· 피크 {esc(d["peak"])}</span></div></div>'''


def shop_card_html(v: dict) -> str:
    survey = pill("실사 등록", "green", "clipboard-check") if v.get("survey") else pill("실사 미등록", "red", "clipboard")
    cert = pill("카페픽 인증", "dark", "certificate") if v.get("certified") else ""
    img = unsplash(CONCEPT_IMG.get(v.get("concept_fit"), CONCEPT_IMG["테이크아웃"]), 720, 360)
    return f'''<div class="relative h-36 overflow-hidden"><img src="{img}" alt="" class="h-full w-full object-cover" loading="lazy">
        <div class="absolute inset-0 bg-gradient-to-t from-black/60 to-transparent"></div>
        <div class="absolute left-3 top-3 flex gap-1.5">{cert}{survey}</div>
        <div class="absolute bottom-3 left-4 text-[.72rem] font-bold tracking-[.15em] text-caramel-light">{esc(v.get("concept_fit", ""))} 추천</div></div>
      <div class="px-5 pb-3 pt-4">
        <div class="text-[.74rem] font-bold text-caramel-dark">{esc(v.get("district_name", ""))} · {esc(v["id"])}</div>
        <h3 class="mt-1 text-[1.05rem] font-extrabold text-espresso">{v["floor"]}층 {v["pyeong"]}평 <span class="text-[.8rem] font-medium text-muted">현재 {esc(v["current_use"])}</span></h3>
        <div class="mt-3 grid grid-cols-3 gap-2 rounded-xl bg-cream px-3 py-2.5">
          {stat("보증금", f'{v["deposit"]:,}만')}{stat("월세", f'{v["rent"]:,}만')}{stat("권리금", f'{v["keymoney"]:,}만')}</div>
        <div class="mt-2.5 text-[.78rem] text-muted">가시성 {esc(v["visibility"])} · 인테리어 {esc(v["interior"])} · {esc(v["seller_type"])}</div></div>'''


def explore_page() -> None:
    districts = (public("/districts", {"items": []}) or {"items": []})["items"]
    shops = (public("/shops", {"items": []}) or {"items": []})["items"]
    if ss.district:
        district_view(ss.district)
        return
    surveyed = sum(1 for v in shops if v.get("survey"))
    page_head("EXPLORE", "상권 탐색", "유동인구·밀도·트렌드가 공개된 상권입니다. 상권을 골라 점포를 비교하고 심화 리포트를 주문하세요. 둘러보기는 무료입니다.",
              pill(f"상권 {len(districts)}곳", "caramel", "map-location-dot") + pill(f"점포 {len(shops)}곳", "gray", "store")
              + pill(f"실사 완료 {surveyed}곳", "green", "clipboard-check"))
    with st.container(key="card-filter", horizontal=True, vertical_alignment="center"):
        q = st.text_input("검색", key="ex_q", placeholder="상권·유형·점포·컨셉 검색 (예: 광교, 오피스, 테이크아웃)",
                          label_visibility="collapsed", icon=":material/search:")
        zone = st.segmented_control("권역", ["전체", *ZONES], default="전체", key="ex_zone", label_visibility="collapsed")
        sort = st.selectbox("정렬", list(SORTS), key="ex_sort", label_visibility="collapsed", width=210)
    q = (q or "").strip()
    by_district: dict[str, list] = {}
    for v in shops:
        by_district.setdefault(v["district"], []).append(v)
    rows = [d for d in districts if (not zone or zone == "전체" or d["zone"] == zone) and (
        not q or any(q in d[k] for k in ("name", "type", "zone", "main_segment"))
        or any(q in s["id"] or q in s["concept_fit"] or q in s["current_use"] for s in by_district.get(d["id"], [])))]
    rows.sort(key=SORTS[sort])
    if not rows:
        empty_state("magnifying-glass", "조건에 맞는 상권이 없습니다", "검색어나 권역 필터를 바꿔 보세요.")
        return
    for col, d in grid(rows):
        with col, st.container(key=f"dc-{d['id']}"):
            html(district_card_html(d))
            if st.button(f"점포 {d['shops']}곳 보기", key=f"ds_{d['id']}", icon=":material/arrow_forward:", icon_position="right", width="stretch"):
                go("explore", district=d["id"])


def district_view(did: str) -> None:
    d = public(f"/districts/{did}")
    if not d:
        go("explore", district=None)
    if st.button("전체 상권", key="back_all", type="tertiary", icon=":material/arrow_back:"):
        go("explore", district=None)
    html(f'''<div class="relative overflow-hidden rounded-3xl shadow-lift">
      <img src="{district_img(did, 1600, 520)}" alt="{esc(d["name"])}" class="h-[300px] w-full object-cover md:h-[260px]">
      <div class="absolute inset-0 bg-gradient-to-r from-espresso/95 via-espresso/70 to-transparent"></div>
      <div class="absolute inset-0 flex flex-col justify-end gap-4 p-6 text-white md:p-9">
        <div class="flex flex-wrap gap-1.5">{pill(d["type"] + " 상권", "glass")}{pill(d["zone"] + " 권역", "glass")}
          {pill("트렌드 " + d["trend"], TREND_TONE.get(d["trend"], "gray"), TREND_ICON.get(d["trend"], "minus"))}{pill("밀도 " + d["density"], DENSITY_TONE.get(d["density"], "gray"))}</div>
        <h1 class="font-serif text-3xl font-black text-white md:text-4xl">{esc(d["name"])}</h1>
        <div class="grid max-w-3xl grid-cols-2 gap-4 text-sm sm:grid-cols-5">
          <div><div class="text-[.7rem] text-[#d6c6b0]">평일 유동</div><b class="text-lg">{d["weekday_flow"]:,}명</b></div>
          <div><div class="text-[.7rem] text-[#d6c6b0]">주말 유동</div><b class="text-lg">{d["weekend_flow"]:,}명</b></div>
          <div><div class="text-[.7rem] text-[#d6c6b0]">카페(300m)</div><b class="text-lg">{d["cafe_count"]}곳</b></div>
          <div><div class="text-[.7rem] text-[#d6c6b0]">평당 임대료</div><b class="text-lg">{d["rent_per_pyeong"]}만 원</b></div>
          <div><div class="text-[.7rem] text-[#d6c6b0]">공실률</div><b class="text-lg">{d["vacancy_pct"]}%</b></div></div></div></div>''')
    html(f'''<div class="flex flex-wrap items-end justify-between gap-2 pt-4"><div><div class="cf-eyebrow">FOR SALE</div>
      <h2 class="cf-title mt-1 text-2xl">판매 중인 점포 {len(d["shops"])}곳</h2></div>
      <span class="text-[.8rem] text-muted">{icon("clock", "mr-1")}피크 {esc(d["peak"])} · 주 고객층 {esc(d["main_segment"])}</span></div>''')
    if not d["shops"]:
        empty_state("store-slash", "판매 중인 점포가 없습니다", "다른 상권을 둘러보세요.")
    for col, v in grid(d["shops"]):
        with col, st.container(key=f"sc-{v['id']}"):
            html(shop_card_html(v | {"district_name": d["name"]}))
            if st.button("상세 · 리포트 주문", key=f"sh_{v['id']}", type="primary", width="stretch"):
                go("shop", shop=v["id"])


# ======================================================================= 점포 상세 · 주문
def shop_page() -> None:
    v = public(f"/shops/{ss.shop}") if ss.shop else None
    if not v:
        empty_state("store-slash", "점포를 찾을 수 없습니다", "상권 탐색에서 다시 골라 주세요.")
        if st.button("상권 탐색으로", key="shop_back0", icon=":material/arrow_back:"):
            go("explore", shop=None)
        return
    price = int((public("/public/overview", {}) or {}).get("price_won") or 49000)
    if st.button(f"{v['district_name']} 상권", key="shop_back", type="tertiary", icon=":material/arrow_back:"):
        go("explore", district=v["district"])
    sv = v.get("survey_summary") or {}
    survey_ok = bool(sv.get("exists"))
    html(f'''<div class="relative overflow-hidden rounded-3xl shadow-lift">
      <img src="{district_img(v["district"], 1600, 480)}" alt="" class="h-[240px] w-full object-cover">
      <div class="absolute inset-0 bg-gradient-to-t from-espresso/95 via-espresso/45 to-transparent"></div>
      <div class="absolute bottom-0 p-6 text-white md:p-8">
        <div class="flex flex-wrap gap-1.5">{pill(v["id"], "glass")}{pill(v["zone"] + " 권역", "glass")}
          {pill("카페픽 인증", "dark", "certificate") if v.get("certified") else ""}{pill("실사 등록", "green", "clipboard-check") if survey_ok else pill("실사 미등록", "red", "clipboard")}</div>
        <h1 class="mt-3 font-serif text-[1.7rem] font-black text-white md:text-[2.2rem]">{esc(v["district_name"])} {v["floor"]}층 {v["pyeong"]}평</h1>
        <p class="mt-1 text-sm text-[#e0d2bf]">현재 {esc(v["current_use"])} · {esc(v["seller_type"])} · 중개사 {esc(v["agent"])} · 등록일 {kdate(v["listed_at"])}</p></div></div>''')
    left, right = st.columns([1.55, 1], gap="large")
    with left:
        html(f'''<div class="grid grid-cols-2 gap-3 md:grid-cols-4">
          <div class="cf-kpi"><span class="cf-kpi-label">보증금</span><b class="cf-kpi-value">{v["deposit"]:,}만 원</b></div>
          <div class="cf-kpi"><span class="cf-kpi-label">월세</span><b class="cf-kpi-value">{v["rent"]:,}만 원</b></div>
          <div class="cf-kpi"><span class="cf-kpi-label">권리금</span><b class="cf-kpi-value">{v["keymoney"]:,}만 원</b></div>
          <div class="cf-kpi"><span class="cf-kpi-label">규모</span><b class="cf-kpi-value">{v["floor"]}층 · {v["pyeong"]}평</b></div></div>''')
        facts = [("eye", "가시성", v["visibility"]), ("paint-roller", "인테리어", v["interior"]), ("square-parking", "주차", v["parking"]),
                 ("users", "상권 밀도", v.get("density", "-")), (TREND_ICON.get(v.get("trend"), "minus"), "트렌드", v.get("trend", "-")),
                 ("mug-saucer", "추천 컨셉", v["concept_fit"])]
        fact_html = "".join(f'''<div class="flex items-center gap-3"><span class="flex h-9 w-9 flex-none items-center justify-center rounded-lg bg-foam text-caramel-dark">{icon(ic)}</span>
            <div><div class="text-[.72rem] text-muted">{lb}</div><b class="text-sm text-espresso">{esc(val)}</b></div></div>''' for ic, lb, val in facts)
        html(f'<div class="cf-card"><h3 class="font-bold text-espresso">매물 정보</h3><div class="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3">{fact_html}</div></div>')
        html(f'''<div class="cf-card border-honey/30 bg-[#fbf6ec]"><div class="flex items-center justify-between gap-2">
            <h3 class="font-bold text-espresso">{icon("quote-left", "mr-1.5 text-caramel")}중개사 설명</h3>{pill("중개사 주장 · 데이터와 다를 수 있음", "amber")}</div>
          <p class="mt-3 text-[.9rem] leading-7 text-bean">{esc(v.get("description", ""))}</p></div>''')
        if survey_ok:
            note = " 판독 불가 페이지가 있어 원본 확인 조건이 붙습니다." if sv.get("review_pages") else ""
            html(f'<div class="flex gap-3 rounded-2xl border border-leaf/25 bg-leaf-soft px-4 py-3 text-sm text-leaf">{icon("clipboard-check", "mt-1")}'
                 f'<span>실사 보고서 등록됨 ({kdate(sv.get("surveyed_at", ""))} 실사).{note} 심화 리포트에서 판독 결과를 확인할 수 있습니다.</span></div>')
        else:
            html(f'<div class="flex gap-3 rounded-2xl border border-berry/25 bg-berry-soft px-4 py-3 text-sm text-berry">{icon("circle-exclamation", "mt-1")}'
                 '<span>실사 보고서가 등록되지 않은 점포입니다 — 근거 없는 분석을 막기 위해 심화 리포트 주문이 불가합니다.</span></div>')
    with right, st.container(key="card-order"):
        html(f'''<div class="flex items-center justify-between"><span class="cf-pill bg-caramel text-white">{icon("file-lines")}심화 리포트</span>
            <span class="text-[.75rem] text-muted">점포 1곳 기준</span></div>
          <div class="mt-3 font-serif text-[2.3rem] font-black leading-none text-espresso">{price:,}<span class="text-base font-semibold text-muted"> 원</span></div>
          <ul class="mt-4 space-y-1.5 text-[.83rem] text-bean">
            <li>{icon("check", "mr-2 text-leaf")}상권 분석 · 손익 시뮬레이션 · 손익분기점</li><li>{icon("check", "mr-2 text-leaf")}실사 보고서 판독 · 중개사 주장 대조</li>
            <li>{icon("check", "mr-2 text-leaf")}인증 창업 컨설턴트 서명 리포트</li><li>{icon("rotate-left", "mr-2 text-leaf")}반려·발행 실패 시 전액 자동 환불</li></ul>
          <div class="my-4 border-t border-dashed border-line"></div>''')
        with st.form("order_form", border=False):
            concept = st.selectbox("창업 컨셉", CONCEPTS, index=CONCEPTS.index(v["concept_fit"]) if v["concept_fit"] in CONCEPTS else 0)
            st.caption("제휴사 견적 동의(선택) — 계약상 항목만 전송되고 내역은 마이페이지에서 공개됩니다")
            c_loan = st.checkbox("다온은행 창업자금 대출 견적 — 희망액·기간·신용등급 구간")
            c_fr = st.checkbox("모카빈 가맹 견적 — 평수·컨셉·권역")
            agree = st.checkbox("심화 리포트 이용 약관에 동의합니다 (분석 반려·발행 실패 시 전액 환불, 발행 후 환불 불가 — 제2조)")
            pay = st.form_submit_button(f"{price:,}원 결제하고 분석 시작", type="primary", width="stretch", disabled=not survey_ok,
                                        icon=":material/credit_card:")
        if pay:
            if not agree:
                st.warning("이용 약관에 동의해야 주문할 수 있습니다")
            else:
                consents = (["loan"] if c_loan else []) + (["franchise"] if c_fr else [])
                with st.spinner("결제하고 AI 에이전트를 출발시키는 중…"):
                    r = api("POST", "/orders", json={"shop_id": ss.shop, "concept": concept, "consents": consents, "agree": agree})
                if r.status_code == 200:
                    go("progress", rid=r.json()["run_id"])
                st.error(str(r.json().get("detail"))[:220])


# ======================================================================= 진행
def progress_view(v: dict) -> None:
    status = v["status"]
    hist = {h["stage"] for h in v.get("history", [])}
    if hist & {"consultant", "edit", "audit", "publish"} or status == "published":
        hist.add("sign")
    # 병렬 수집 노드(실사·상권·손익·제휴)는 히스토리를 남기지 않는다 — 뒤 단계가 끝났으면 앞 단계도 끝난 것이다
    last = max((i for i, (k, *_) in enumerate(STEPS) if k in hist), default=-1)
    done_stages = {k for i, (k, *_) in enumerate(STEPS) if i <= last}
    current = next((s for s, *_ in STEPS if s not in done_stages), None) if status in IN_PROGRESS else None
    items = []
    for key, label, ic in STEPS:
        if key in done_stages:
            cls, dot, sub = "done", f'<span class="dot bg-caramel text-white">{icon("check")}</span>', '<span class="text-[.74rem] text-leaf">완료</span>'
        elif key == current:
            cls, dot, sub = "", f'<span class="dot bg-espresso text-caramel-light ring-4 ring-caramel/25">{icon(ic, "fa-beat-fade")}</span>', '<span class="text-[.74rem] font-bold text-caramel-dark">진행 중</span>'
        else:
            cls, dot, sub = "", f'<span class="dot border-2 border-latte bg-paper text-muted">{icon(ic)}</span>', '<span class="text-[.74rem] text-muted">대기</span>'
        items.append(f'<li class="{cls}">{dot}<div class="pt-1"><b class="text-sm text-espresso">{label}</b><br>{sub}</div></li>')
    left, right = st.columns([1.2, 1], gap="large")
    with left:
        html(f'<div class="cf-card"><h3 class="mb-5 font-bold text-espresso">{icon("gears", "mr-1.5 text-caramel")}에이전트 진행 상황</h3>'
             f'<ul class="cf-timeline">{"".join(items)}</ul></div>')
    with right:
        if status in ("pending_consultant", "pending_audit"):
            html(f'''<div class="cf-card border-honey/40"><span class="flex h-12 w-12 items-center justify-center rounded-full bg-honey-soft text-lg text-honey">{icon("signature")}</span>
              <h3 class="mt-4 font-bold text-espresso">AI 분석 완료 — {"컨설턴트 서명" if status == "pending_consultant" else "품질감사 2차 확인"} 대기</h3>
              <p class="mt-2 text-sm leading-7 text-muted">이제 <b class="text-bean">창업 컨설턴트가 검토·서명</b>합니다. 서명이 끝나면 내 리포트에 도착하고,
                반려되면 결제 대금은 자동으로 전액 환불됩니다.</p></div>''')
        elif status == "published":
            html(f'''<div class="cf-card border-leaf/40"><span class="flex h-12 w-12 items-center justify-center rounded-full bg-leaf-soft text-lg text-leaf">{icon("mug-hot")}</span>
              <h3 class="mt-4 font-bold text-espresso">리포트가 발행됐습니다!</h3><p class="mt-2 text-sm text-muted">컨설턴트 서명이 끝난 리포트가 내 리포트 함에 도착했습니다.</p></div>''')
        elif status in ("refunded", "reject_failed", "publish_failed", "failed", "expired", "archived"):
            html(f'''<div class="cf-card border-berry/40"><span class="flex h-12 w-12 items-center justify-center rounded-full bg-berry-soft text-lg text-berry">{icon("rotate-left")}</span>
              <h3 class="mt-4 font-bold text-espresso">{esc(v.get("status_label") or "분석 반려")}</h3>
              <p class="mt-2 text-sm text-muted">분석이 반려되었거나 발행에 실패해 결제 대금이 전액 환불됩니다(약관 제2조). 결제·환불 내역은 마이페이지에서 확인하세요.</p></div>''')
        else:
            html(f'''<div class="cf-card"><span class="flex h-12 w-12 items-center justify-center rounded-full bg-sky-soft text-lg text-sky">{icon("spinner", "fa-spin")}</span>
              <h3 class="mt-4 font-bold text-espresso">AI 에이전트가 분석 중입니다</h3>
              <p class="mt-2 text-sm text-muted">실사 판독 · 상권 분석 · 손익 시뮬레이션 · 제휴 견적이 LangGraph 로 동시에 진행됩니다. 이 화면은 자동으로 갱신됩니다.</p></div>''')
        with st.container(horizontal=True):
            if status == "published" and st.button("리포트 보기", key="pg_view", type="primary", icon=":material/description:"):
                go("reports")
            if st.button("내 리포트", key="pg_list", icon=":material/folder_open:"):
                go("reports")
            if st.button("새로고침", key="pg_refresh", type="tertiary", icon=":material/refresh:"):
                st.rerun()


@st.fragment(run_every=3)
def live_progress(rid: str) -> None:
    """분석이 도는 동안만 3초마다 다시 그린다. 끝나면 전체를 다시 그려 자동 갱신을 멈춘다."""
    v = get(f"/runs/{rid}")
    if v:
        progress_view(v)
    if not v or v["status"] not in RUNNING:
        st.rerun()


def progress_page() -> None:
    if not ss.rid:
        go("reports")
    v = get(f"/runs/{ss.rid}")
    page_head("ORDER STATUS", "심화 리포트 분석", esc(v.get("headline") or ss.rid) if v else "분석을 준비하고 있습니다…")
    if not v:
        st.info("분석을 준비하고 있습니다… 잠시 후 새로고침하세요.")
        if st.button("새로고침", key="pg_refresh0", icon=":material/refresh:"):
            st.rerun()
        return
    if v["status"] in RUNNING:
        live_progress(ss.rid)
    else:
        progress_view(v)


# ======================================================================= 내 리포트
def reports_page() -> None:
    data = get("/my/reports", {"reports": []}) or {"reports": []}
    runs = get("/my/runs", {"runs": []}) or {"runs": []}
    running = [r for r in runs["runs"] if r["status"] in IN_PROGRESS]
    page_head("MY REPORTS", "내 리포트", "컨설턴트 서명이 끝난 리포트만 이곳에 도착합니다.",
              pill(f"발행 {len(data['reports'])}건", "green", "file-circle-check") + pill(f"진행 중 {len(running)}건", "amber", "hourglass-half"))
    if running:
        html('<h3 class="pt-2 text-sm font-bold text-muted">진행 중인 주문</h3>')
        for r in running:
            with st.container(key=f"acct-run-{r['run_id']}", horizontal=True, vertical_alignment="center"):
                html(f'''<div class="flex items-center gap-3"><span class="flex h-10 w-10 flex-none items-center justify-center rounded-full bg-sky-soft text-sky">{icon("hourglass-half")}</span>
                  <div class="min-w-0"><b class="text-espresso">{esc(r.get("headline") or r["shop_id"])}</b>
                  <div class="mt-0.5">{pill(r["status_label"], STATUS_TONE.get(r["status"], "gray"))}</div></div></div>''')
                if st.button("진행 보기", key=f"prog_{r['run_id']}", icon=":material/arrow_forward:", icon_position="right"):
                    go("progress", rid=r["run_id"])
    if not data["reports"]:
        empty_state("mug-hot", "아직 발행된 리포트가 없습니다", "상권 탐색에서 점포를 골라 심화 리포트를 주문해 보세요 — 컨설턴트 서명 전에는 고객에게 보이지 않습니다.")
        if st.button("상권 둘러보기", key="rep_explore", type="primary", icon=":material/storefront:"):
            go("explore")
        return
    html('<h3 class="pt-3 text-sm font-bold text-muted">발행된 리포트</h3>')
    for i, rep in enumerate(data["reports"]):
        d = rep["report"]
        with st.expander(f"{rep['published_at'][:10]} 발행 · {d.get('headline', '')}", expanded=i == 0, icon=":material/description:"):
            show_report(d, signed_by=rep.get("signed_by", ""), audited_by=rep.get("audited_by", ""))
            with st.container(horizontal=True, vertical_alignment="center"):
                html('<span class="text-[.82rem] text-muted">이 리포트가 도움이 됐나요?</span>', width="content")
                if st.button("도움됐어요", key=f"up_{rep['run_id']}", icon=":material/thumb_up:"):
                    api("POST", "/feedback", json={"run_id": rep["run_id"], "score": 1.0})
                    st.toast("피드백 감사합니다", icon=":material/favorite:")
                if st.button("아쉬워요", key=f"dn_{rep['run_id']}", icon=":material/thumb_down:"):
                    api("POST", "/feedback", json={"run_id": rep["run_id"], "score": 0.0})
                    st.toast("피드백 감사합니다 — 더 정확해지는 데 씁니다")


# ======================================================================= 물어보기
CHIPS = ["모카빈 가맹본부 폐점률은?", "폐점률 낮은 프랜차이즈 추천해줘", "브런치 카페에 맞는 점포 있어?", "창업 점수는 어떻게 계산해?", "상담원 연결해 주세요"]


def ask(question: str) -> None:
    ss.chat.append(("user", question))
    with st.spinner("근거를 찾는 중…"):
        r = api("POST", "/chat", json={"question": question})
    ss.chat.append(("ai", r.json() if r.status_code == 200 else {"lines": [{"text": "오류가 났습니다 — 잠시 후 다시 시도하세요", "refs": []}]}))
    st.rerun()


def chat_page() -> None:
    with st.container(key="narrow-chat"):
        page_head("ASK CAFEPICK", "물어보기", "내 리포트·점포·상권·프랜차이즈를 물어보세요. 공개 근거가 있는 것만 답하고, 수익 보장·원가·남의 정보는 답하지 않습니다.")
        if not ss.chat:
            html(f'''<div class="cf-card flex items-center gap-4"><span class="flex h-12 w-12 flex-none items-center justify-center rounded-full bg-espresso text-caramel-light">{icon("robot")}</span>
              <div><b class="text-espresso">무엇이든 물어보세요</b><p class="text-sm text-muted">아래 예시를 눌러 시작하거나, 아래 입력창에 직접 질문하세요.</p></div></div>''')
            with st.container(key="chat-chips", horizontal=True):
                for i, c in enumerate(CHIPS):
                    if st.button(c, key=f"chip{i}"):
                        ask(c)
        for role, msg in ss.chat:
            if role == "user":
                html(f'<div class="cf-chatline me flex justify-end"><div class="cf-bubble">{esc(msg)}</div></div>')
                continue
            body = "".join(f"<div class='my-1'>{cite(ln['text'], ln.get('refs', []), {})}</div>" for ln in msg.get("lines", []))
            meta = " · ".join(x for x in (esc(msg.get("note", "")), esc(msg.get("route", "")), "캐시" if msg.get("cached") else "") if x)
            note = f"<div class='mt-1.5 text-[.72rem] text-muted'>{meta}</div>" if meta else ""
            ticket = (f"<div class='mt-1.5 text-[.78rem] font-semibold text-leaf'>{icon('headset', 'mr-1')}상담 티켓 #{msg['ticket']} 접수 — 매니저가 확인합니다</div>"
                      if msg.get("ticket") else "")
            html(f'''<div class="cf-chatline ai flex items-start gap-2.5"><span class="flex h-8 w-8 flex-none items-center justify-center rounded-full bg-espresso text-[.8rem] text-caramel-light">{icon("mug-hot")}</span>
              <div class="cf-bubble">{body}{note}{ticket}</div></div>''')
        q = st.chat_input("질문을 입력하세요…", key="chat_q")
        if ss.chat and st.button("대화 지우기", key="chat_clear", type="tertiary", icon=":material/delete_sweep:"):
            ss.chat = []
            st.rerun()
    if q and q.strip():
        ask(q.strip())


# ======================================================================= 마이페이지
def mypage() -> None:
    me = get("/me", {}) or {}
    page_head("MY PAGE", "마이페이지", "내 창업 프로필과 결제·환불, 개인정보 제3자 제공 내역을 확인하세요.")
    chips = [("wallet", f"예산 {(me.get('budget') or 0):,}만 원"), ("mug-saucer", me.get("concept") or "컨셉 미정"),
             ("briefcase", f"카페 경력 {me.get('cafe_exp') or '-'}"), ("credit-card", f"신용등급 구간 {me.get('credit_band') or '-'}"),
             ("location-dot", ", ".join(me.get("hope_zones") or []) or "희망 권역 미정")]
    html(f'''<div class="relative overflow-hidden rounded-3xl bg-espresso p-6 text-white shadow-lift md:p-8">
      <div class="absolute -right-16 -top-16 h-64 w-64 rounded-full bg-caramel/30 blur-3xl"></div>
      <div class="relative flex flex-col gap-5 md:flex-row md:items-center">
        <span class="flex h-16 w-16 flex-none items-center justify-center rounded-2xl bg-caramel font-serif text-2xl font-black">{esc((me.get("name") or "?")[:1])}</span>
        <div><h2 class="font-serif text-2xl font-bold text-white">{esc(me.get("name", ""))}<span class="ml-2 text-sm font-normal text-[#cdbda7]">{esc(me.get("customer_id", ""))}</span></h2>
          <div class="mt-3 flex flex-wrap gap-2">{"".join(pill(t, "glass", ic) for ic, t in chips)}</div></div></div></div>''')
    left, right = st.columns(2, gap="medium")
    with left:
        pays = (get("/my/payments", {"items": []}) or {"items": []})["items"]
        rows = "".join(f'''<li class="cf-row"><span class="mt-0.5">{pill("환불 완료", "red") if p.get("refund") else pill("결제 완료", "green")}</span>
            <div class="min-w-0 flex-1"><div class="flex justify-between gap-2"><b class="text-espresso">{p["amount"]:,}원</b><span class="text-[.76rem] text-muted">{p["at"][:16].replace("T", " ")}</span></div>
            <div class="text-[.78rem] text-muted">점포 {esc(p["shop_id"])}</div>
            {f'<div class="text-[.76rem] text-berry">환불 사유: {esc(p["refund"].get("reason", ""))}</div>' if p.get("refund") else ""}</div></li>''' for p in pays)
        html(f'''<div class="cf-card h-full"><h3 class="font-bold text-espresso">{icon("receipt", "mr-1.5 text-caramel")}결제·환불 내역</h3>
          {f'<ul class="mt-3">{rows}</ul>' if pays else '<p class="mt-3 text-sm text-muted">결제 내역이 없습니다</p>'}</div>''')
    with right:
        sharing = (get("/my/sharing", {"items": []}) or {"items": []})["items"]
        rows = "".join(f'''<li class="cf-row"><span class="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-sky-soft text-sky">{icon("share-nodes")}</span>
            <div class="min-w-0 flex-1"><div class="flex flex-wrap items-center gap-1.5"><b class="text-espresso">{esc(it["provider"])}</b>
            {pill(it["status"], "green" if it["status"] == "completed" else "gray")}</div><div class="text-[.78rem] text-muted">{esc(it["purpose"])}</div>
            <div class="text-[.76rem] text-muted">보낸 항목: {esc(", ".join(it["fields"]))}</div></div></li>''' for it in sharing)
        html(f'''<div class="cf-card h-full"><h3 class="font-bold text-espresso">{icon("user-shield", "mr-1.5 text-caramel")}개인정보 제3자 제공 내역</h3>
          <p class="mt-1 text-[.78rem] text-muted">동의한 견적만, 계약상 항목만. 값은 기록하지 않고 항목 이름만 남깁니다.</p>
          {f'<ul class="mt-2">{rows}</ul>' if sharing else '<p class="mt-3 text-sm text-muted">제공 내역이 없습니다</p>'}</div>''')
    if ss.oauth:
        with st.expander("로그인 보안 흐름 (OAuth 2.1 + PKCE + OIDC)", icon=":material/encrypted:"):
            steps = "".join(f'<li class="cf-row"><b class="w-28 flex-none text-espresso">{esc(label)}</b><span class="cf-hash">{esc(txt)}</span></li>'
                            for label, txt in ss.oauth["steps"])
            html(f'<ul>{steps}</ul><div class="mt-2 text-[.76rem] text-muted">scope: {esc(ss.oauth["scope"])}</div>')
