"""공용 렌더 조각 — 배지·리포트 문서 HTML."""
from __future__ import annotations

import streamlit as st


def esc(x) -> str:
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def pill(text: str, tone: str = "gray") -> str:
    return f'<span class="cf-pill {tone}">{esc(text)}</span>'


VERDICT_TONE = {"창업 추천": "green", "조건부 추천": "amber", "창업 비추천": "red", "추천": "green", "조건부": "amber", "비추천": "red"}
STATUS_TONE = {"running": "blue", "paid": "blue", "pending_consultant": "amber", "pending_audit": "amber", "published": "green",
               "refunded": "red", "reject_failed": "red", "failed": "red", "rejected": "red", "publish_failed": "red"}


def vpill(verdict_label: str, score=None) -> str:
    tone = VERDICT_TONE.get(verdict_label, "gray")
    return pill(f"{verdict_label} {score}점" if score is not None else verdict_label, tone)


def html(x: str) -> None:
    st.markdown(x, unsafe_allow_html=True)


def kdate(iso: str) -> str:
    return f"{iso[:4]}년 {int(iso[5:7])}월 {int(iso[8:10])}일" if len(iso) >= 10 else iso


SEC_TITLE = {"summary": "분석 요약", "market": "상권 분석", "simulation": "손익 시뮬레이션 · 초기 투자비", "survey": "점포 실사 보고서",
             "seller": "중개사 설명(중개사 주장)", "cost": "제휴사 견적", "fit": "나에게 맞는지", "condition": "계약 전에 꼭 확인할 조건",
             "ask": "임대인·중개사에게 물어볼 질문", "note": "컨설턴트 의견"}


def report_html(d: dict, refs: dict | None = None, signed_by: str = "", audited_by: str = "") -> str:
    refs = refs or d.get("refs", {})
    vd = d.get("verdict", {})
    out = ['<div class="cf-doc">']
    out.append(f'<h2 class="docttl">{esc(d.get("headline", ""))}</h2>')
    out.append(f'<div class="docmeta">분석 기준일 {kdate(d.get("as_of", ""))} · 점포 {esc(d.get("shop_id", ""))} · 컨셉 {esc(d.get("concept", ""))} · '
               f'{vpill(vd.get("label", vd.get("verdict", "")), vd.get("score"))}</div>')
    sim = d.get("simulation") or {}
    if sim.get("bep_cups"):
        profit = sim.get("monthly_profit", 0)
        color = "var(--green)" if profit >= 0 else "var(--red)"
        out.append(f'''<div class="cf-grid c3" style="margin:10px 0 4px">
          <div class="cf-kpi"><span>예상 판매 / 손익분기</span><b>{sim.get("daily_cups")}잔 / {sim.get("bep_cups")}잔<small style="font-size:.7rem"> /일</small></b></div>
          <div class="cf-kpi"><span>추정 월매출</span><b>{sim.get("monthly_sales", 0):,}만 원</b></div>
          <div class="cf-kpi"><span>추정 월손익</span><b style="color:{color}">{"+" if profit >= 0 else ""}{profit:,}만 원</b></div>
        </div>''')
    for key, lines in (d.get("sections") or {}).items():
        if not lines:
            continue
        out.append(f'<h4 class="sec">{SEC_TITLE.get(key, key)}</h4>')
        for l in lines:
            cls = "ln" + (" ext" if l.get("external") else "") + (" cond" if l.get("kind") == "condition" else "")
            txt = esc(l["text"])
            for r in l.get("refs", []):
                txt = txt.replace(f"[{r}]", f'<span class="ref">[{r}]</span>')
            out.append(f'<div class="{cls}">{txt}</div>')
    out.append(f'<div style="margin-top:16px;font-size:.78rem;color:var(--muted)">{esc(d.get("disclaimer", ""))}</div>')
    sign_bits = []
    if signed_by or d.get("edited_by"):
        sign_bits.append(f"인증 창업 컨설턴트 <b>{esc(signed_by or d.get('edited_by'))}</b> 서명")
    if audited_by:
        sign_bits.append(f"품질감사 <b>{esc(audited_by)}</b> 2차 확인")
    if d.get("report_hash"):
        sign_bits.append(f'리포트 지문 <span class="cf-hash">{d["report_hash"][:24]}…</span>')
    if sign_bits:
        out.append(f'<div class="cf-sign-row">{" · ".join(sign_bits)}</div>')
    out.append("</div>")
    return "".join(out)


def show_report(d: dict, refs: dict | None = None, signed_by: str = "", audited_by: str = "") -> None:
    html(report_html(d, refs, signed_by, audited_by))
