"""cafepick 화면 — 커머스형 반응형 웹. (Day020 Streamlit, Day107 클라이언트, Day008 SSE 수신, Day009·010 OAuth/OIDC 클라이언트)

실행: streamlit run ui/app.py --server.port 8571
인가 서버(:8071)·API(:8070)·제휴사 A2A 2곳(:8072·:8073)이 없으면 boot_api() 가 자식 프로세스로 띄운다(Streamlit Cloud 대응).

구조(일반 커머스 웹사이트와 같다)
- 랜딩: 헤더 + 히어로·기능·절차·샘플·가격·FAQ 섹션 + 푸터
- 로그인 / 회원가입: 별도 페이지. 회원가입은 실제로 계정을 만든다(인가 서버 원장)
- 고객 앱: 상권 탐색 · 점포 상세(심화 리포트 주문·결제) · 내 리포트 · 물어보기 · 마이페이지
- 직원 콘솔: 분석 라인(컨설턴트 서명) · 품질감사 · 상담 큐 · 운영(추적·Gateway·A2A·커머스·비용·품질·Lake)
반응형은 theme.css 의 미디어 쿼리가 맡는다(모바일에서 그리드가 1열로 실제 재배치).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT))
sys.path.append(str(Path(__file__).resolve().parent))   # 뒤에 붙여야 ui/app.py 가 app 패키지를 가리지 않는다

st.set_page_config(page_title="cafepick · 카페 창업, 데이터로 결정하세요", page_icon="☕", layout="wide")
st.markdown(f"<style>{(Path(__file__).parent / 'theme.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

from cf_client import API, AS_URL, BANK_URL, FRANCHISE_URL, api, do_login, get, go, init_state, logout, public, ss, step_up  # noqa: E402


@st.cache_resource
def boot_api() -> str:
    """인가 서버·제휴사 2곳·API 가 없으면 uvicorn 자식 프로세스로 띄운다. /health 의 코드 해시가 같을 때만 기존 서버를 쓴다."""
    import signal
    import subprocess
    import time
    from urllib.parse import urlparse

    from app.buildsig import code_hash
    url = urlparse(API)
    if url.hostname not in ("localhost", "127.0.0.1") or os.getenv("CF_NO_SPAWN"):
        return "external"
    mine = code_hash(ROOT)

    def build_of(u: str) -> str | None:
        try:
            r = httpx.get(f"{u}/health", timeout=1.5).json()
            return r.get("build", "partner" if "partner" in r else None)
        except (httpx.HTTPError, ValueError):
            return None

    def kill_port(port: int) -> None:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
            for line in out.splitlines():
                if f":{port} " in line and "LISTENING" in line:
                    subprocess.run(["taskkill", "/PID", line.split()[-1], "/F", "/T"], capture_output=True)
            return
        inodes = set()
        for proto in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for line in Path(proto).read_text().splitlines()[1:]:
                    p = line.split()
                    if p[3] == "0A" and int(p[1].split(":")[1], 16) == port:
                        inodes.add(f"socket:[{p[9]}]")
            except OSError:
                pass
        for proc in Path("/proc").iterdir():
            if proc.name.isdigit():
                try:
                    if any(os.readlink(fd) in inodes for fd in (proc / "fd").iterdir()):
                        os.kill(int(proc.name), signal.SIGTERM)
                except OSError:
                    continue

    targets = [("app.security.aserver:app", AS_URL), ("app.a2a.partners:bank_app", BANK_URL),
               ("app.a2a.partners:franchise_app", FRANCHISE_URL), ("app.main:app", API)]
    builds = {u: build_of(u) for _, u in targets}
    if builds[API] == mine and builds[AS_URL] == mine and builds[BANK_URL] and builds[FRANCHISE_URL]:
        return "already-running"
    for u, b in builds.items():
        if b is not None:
            kill_port(urlparse(u).port)
    time.sleep(1.0)
    env = dict(os.environ)
    try:
        for key, val in st.secrets.items():
            if key not in env and isinstance(val, (str, int, float, bool)) and str(val):
                env[key] = str(val)
    except Exception:
        pass
    env["API_PORT"] = str(url.port)
    log = open(ROOT / ".api_boot.log", "ab")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    for target, u in targets:
        subprocess.Popen([sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(urlparse(u).port)],
                         cwd=str(ROOT), stdout=log, stderr=log, creationflags=flags, env=env)
    for _ in range(360):
        if build_of(API) == mine and build_of(AS_URL) == mine and build_of(BANK_URL) and build_of(FRANCHISE_URL):
            return "spawned"
        time.sleep(0.25)
    return "failed"


BOOT = boot_api()
init_state()

CUSTOMERS = [("dojeon", "나도전", "퇴직 후 첫 창업 · 예산 1.5억", "브런치 카페 희망 · 경기", "SH-1001"),
             ("sohee", "윤소희", "20대 디저트 창업 · 예산 8천만", "제과제빵 자격 2종", "SH-1002"),
             ("gogyeol", "고결", "바리스타 출신 · 예산 6천만", "테이크아웃 전문 · 시프트 매니저 경력", "SH-1003")]
STAFF = [("kim.cons", "김모란", "consultant", "도심·서부 인증 창업 컨설턴트", "서울 도심·서부 권역 리포트 검토·서명"),
         ("hong.cons", "홍기흥", "consultant", "동부·경기·인천 수석 컨설턴트", "동부·경기·인천 권역 리포트 검토·서명"),
         ("park.qa", "박미금", "auditor", "품질감사", "비추천·과밀·판독 불가 2차 확인 · 감사 로그(step-up)"),
         ("lee.cs", "이오리", "counselor", "고객상담 매니저", "AI 챗에서 넘어온 상담 연결 처리"),
         ("choi.ops", "최강남", "ops", "플랫폼 운영", "실행 추적 · Gateway · A2A · 커머스 saga · 비용 · 품질")]
NODE_KO = {"plan": "접수·계획", "surveyor": "실사 보고서 판독", "analyst": "상권·유동·트렌드 분석", "financier": "손익 시뮬레이션",
           "partner": "제휴사 견적(A2A)", "judge": "분석 기준표 계산", "writer": "리포트 작성", "critic": "근거·고지 검증",
           "sign": "컨설턴트 서명 대기", "publish": "발행", "refund": "환불"}


# ======================================================================= 공용 조각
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


def header() -> None:
    u = ss.user
    right = ""
    if u:
        right = (f'<a href="#" style="pointer-events:none;color:var(--muted)">{esc(u["name"])} · {esc(u.get("title") or "고객")}</a>')
    html(f'''<div class="cf-header"><div class="cf-header-in">
      <div class="cf-logo"><span class="cup">☕</span><span>cafepick<small>CAFE STARTUP INTELLIGENCE</small></span></div>
      <nav class="cf-nav">{right}</nav></div></div>''')


def footer() -> None:
    html('''<div class="cf-footer"><div class="cf-footer-in">
      <div><h5>☕ cafepick</h5><p>AI 에이전트가 수집·분석하고, 인증 창업 컨설턴트가 서명하는 카페 창업 상권 분석 플랫폼.<br>
        모든 수치는 추정치이며 수익을 보장하지 않습니다. (교육용 가상 서비스 · LG CNS AI캠퍼스 MCP Agentic 프로젝트)</p></div>
      <div><h5>서비스</h5><ul><li>상권 탐색</li><li>심화 리포트</li><li>프랜차이즈 비교</li><li>창업자금 견적</li></ul></div>
      <div><h5>신뢰 장치</h5><ul><li>컨설턴트 서명 후 발행 100%</li><li>분석 반려 시 전액 환불</li><li>개인정보 최소 제공</li><li>Release Gate 8관문</li></ul></div>
      <div><h5>제휴</h5><ul><li>다온은행 — 창업자금 대출 견적</li><li>모카빈 — 가맹 견적</li></ul></div>
      <div class="bottom"><span>© 2027 cafepick by 카픽(가상) · 교육용 데이터이며 실제 상권·점포가 아닙니다</span><span>OAuth 2.1 + PKCE · MCP × 7 · LangGraph</span></div>
    </div></div>''')


def kdate(iso: str) -> str:
    return f"{iso[:4]}년 {int(iso[5:7])}월 {int(iso[8:10])}일" if len(iso) >= 10 else iso


# ======================================================================= 리포트 렌더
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
        out.append(f'''<div class="cf-grid c3" style="margin:10px 0 4px">
          <div class="cf-kpi"><span>예상 판매 / 손익분기</span><b>{sim.get("daily_cups")}잔 / {sim.get("bep_cups")}잔<small style="font-size:.7rem"> /일</small></b></div>
          <div class="cf-kpi"><span>추정 월매출</span><b>{sim.get("monthly_sales", 0):,}만 원</b></div>
          <div class="cf-kpi"><span>추정 월손익</span><b style="color:{"var(--green)" if profit >= 0 else "var(--red)"}">{"+" if profit >= 0 else ""}{profit:,}만 원</b></div>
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


# ======================================================================= 랜딩
def landing() -> None:
    ov = public("/public/overview", {}) or {}
    html(f'''<div class="cf-hero"><div class="cf-hero-in">
      <div>
        <div class="eyebrow">CAFE STARTUP INTELLIGENCE</div>
        <h1>카페 창업,<br><em>감</em>이 아니라 <em>데이터</em>로.</h1>
        <p class="sub">유동인구 · 임대료 부담 · 경쟁 밀도 · 소비 지수를 AI 에이전트가 수집해 손익 시뮬레이션과 손익분기점을 계산하고,
        <b>인증 창업 컨설턴트가 서명</b>해야만 발행되는 심화 리포트.<br>분석이 반려되면 결제 대금은 자동으로 전액 환불됩니다.</p>
        <div class="cf-hero-btns"><span id="cta-a"></span><span id="cta-b"></span></div>
        <div class="cf-hero-stats">
          <div><b>{ov.get("districts", 12)}</b><span>분석 상권</span></div>
          <div><b>{ov.get("agents", 8)}</b><span>AI 에이전트</span></div>
          <div><b>MCP ×{ov.get("mcp_servers", 7)}</b><span>데이터 서버</span></div>
          <div><b>100%</b><span>컨설턴트 서명 후 발행</span></div>
        </div>
      </div>
      <div class="cf-hero-card">
        <h4>심화 리포트 샘플</h4>
        <div class="score-big">87<small>점 · 조건부 추천</small></div>
        <div class="cf-bar"><i style="width:87%"></i></div>
        <ul><li>손익분기 하루 29잔 · 예상 판매 47잔</li><li>예상 월손익 +311만 원(추정)</li><li>⚠ 실사 보고서 3쪽 판독 불가 — 원본 확인 조건</li></ul>
        <div class="sign">인증 창업 컨설턴트 서명 · 품질감사 2차 확인 후 발행</div>
      </div>
    </div></div>''')
    c1, c2, _ = st.columns([1.6, 1.6, 7])
    with c1:
        if st.button("상권 둘러보기", type="primary", key="hero_go"):
            go("explore" if ss.user else "login")
    with c2:
        if st.button("무료로 시작하기", key="hero_signup"):
            go("signup" if not ss.user else "explore")

    html('''<div class="cf-sec" id="features"><div class="cf-wrap">
      <div class="cf-sec-head"><div class="eyebrow">WHY CAFEPICK</div><h2>창업 실패의 이유는 대부분 입지입니다</h2>
        <p>감에 의존한 입지 선택, 중개사의 장밋빛 설명, 읽기 어려운 통계. cafepick 은 데이터를 모아 사람이 검증한 결론만 드립니다.</p></div>
      <div class="cf-grid">
        <div class="cf-card"><div class="ic">📊</div><h3>손익 시뮬레이션</h3><p>유동인구 × 컨셉 포착률 × 가시성으로 하루 판매량을 추정하고, 고정비·재료비를 반영한 월손익과 손익분기점(잔/일)을 계산합니다.</p></div>
        <div class="cf-card"><div class="ic">🏪</div><h3>경쟁·밀도 분석</h3><p>반경 300m 카페 수와 상권 유형으로 밀도를 판정합니다. 과밀 상권에서의 '성업 중'이라는 말은 치열한 경쟁의 뜻이기도 합니다.</p></div>
        <div class="cf-card"><div class="ic">✍️</div><h3>컨설턴트 서명제</h3><p>AI 가 쓰고 인증 창업 컨설턴트가 서명합니다. 비추천·판독 불가 판정은 품질감사가 한 번 더 확인합니다. 서명 없는 리포트는 발행되지 않습니다.</p></div>
        <div class="cf-card"><div class="ic">💸</div><h3>반려 시 전액 환불</h3><p>컨설턴트가 분석을 반려하거나 발행이 실패하면 결제 대금이 자동으로 전액 환불됩니다. 리포트가 발행되기까지 돈은 묶여 있을 뿐입니다.</p></div>
      </div></div></div>''')

    html('''<div class="cf-sec alt"><div class="cf-wrap">
      <div class="cf-sec-head"><div class="eyebrow">HOW IT WORKS</div><h2>주문에서 서명까지, 4단계</h2></div>
      <div class="cf-steps">
        <div class="cf-step"><h4>점포 고르기</h4><p>상권 탐색에서 유동인구·밀도·트렌드를 비교하고 마음에 드는 점포를 고릅니다. 둘러보기는 무료입니다.</p></div>
        <div class="cf-step"><h4>심화 리포트 주문</h4><p>컨셉을 정해 주문하면 AI 에이전트 8개가 실사 보고서 판독·상권 분석·손익 시뮬레이션을 병렬로 수행합니다.</p></div>
        <div class="cf-step"><h4>컨설턴트 서명</h4><p>작성된 초안은 근거·고지 검증(critic)을 거쳐 담당 권역 컨설턴트가 검토하고 서명합니다. 필요하면 수정·재작성·반려합니다.</p></div>
        <div class="cf-step"><h4>발행·환불 보장</h4><p>서명된 리포트만 내 함에 도착합니다. 반려되면 약관대로 결제 대금이 자동 환불됩니다.</p></div>
      </div></div></div>''')

    html(f'''<div class="cf-sec"><div class="cf-wrap">
      <div class="cf-sec-head"><div class="eyebrow">PRICING</div><h2>심화 리포트 한 편, {settings_price():,}원</h2>
        <p>창업에 수천만 원을 걸기 전, 입지 검증에 쓰는 가장 작은 비용.</p></div>
      <div class="cf-price"><div class="tag">심화 리포트</div>
        <div class="amount">{settings_price():,}<small> 원 / 점포 1곳</small></div>
        <ul>
          <li>상권 통계 · 유동인구 곡선 · 소비 지수 분석</li>
          <li>손익 시뮬레이션 · 손익분기점 · 초기 투자비</li>
          <li>점포 실사 보고서 판독(스캔 OCR) · 판독 불가 고지</li>
          <li>중개사 주장과 데이터의 대조 — 과장 광고 걸러내기</li>
          <li>인증 창업 컨설턴트 서명 · 필요시 품질감사 2차</li>
          <li>제휴 견적(선택): 다온은행 창업자금 · 모카빈 가맹</li>
          <li class="no">수익 보장은 없습니다 — 추정치와 근거를 드릴 뿐입니다</li>
        </ul>
        <div class="cf-refund-note"><b>약관 제2조.</b> 컨설턴트가 분석을 반려하거나 발행이 실패하면 전액 자동 환불. 리포트가 발행된 후에는 환불되지 않습니다.</div>
      </div></div></div>''')
    footer()


def settings_price() -> int:
    return 49000


# ======================================================================= 인증 페이지
def login_page() -> None:
    html('''<div class="cf-sec"><div class="cf-wrap" style="max-width:520px">
      <div class="cf-sec-head"><div class="eyebrow">SIGN IN</div><h2>로그인</h2><p>OAuth 2.1 인가 코드 + PKCE(S256) + OIDC 로 안전하게.</p></div></div></div>''')
    tab1, tab2 = st.tabs(["고객", "임직원"])
    with tab1:
        html('<div class="cf-card" style="padding:14px 18px;margin-bottom:10px"><b style="font-size:.9rem">시연 계정</b><p style="font-size:.82rem;margin-top:4px">비밀번호는 모두 <code>demo1234</code>. 회원가입으로 만든 계정도 로그인할 수 있습니다.</p></div>')
        for uname, name, desc, extra, shop in CUSTOMERS:
            c1, c2 = st.columns([4, 1.2])
            with c1:
                html(f'<div class="cf-card" style="padding:12px 16px"><b>{name}</b> <span style="color:var(--muted);font-size:.83rem">{desc} · {extra}</span></div>')
            with c2:
                if st.button("입장", key=f"in_{uname}", type="primary"):
                    if do_login(uname, "customer"):
                        go("explore")
        html('<div style="margin:14px 0 4px;font-size:.85rem;color:var(--muted)">또는 가입한 아이디로</div>')
        idv = st.text_input("아이디", key="login_id", placeholder="영문 소문자 3~20자")
        pwv = st.text_input("비밀번호", type="password", key="login_pw")
        if st.button("로그인", key="login_btn", type="primary"):
            if do_login(idv.strip().lower(), "customer", password=pwv):
                go("explore")
        if st.button("아직 회원이 아니라면 — 회원가입", key="to_signup"):
            go("signup")
    with tab2:
        for uname, name, role, title, desc in STAFF:
            c1, c2 = st.columns([4, 1.2])
            with c1:
                html(f'<div class="cf-card" style="padding:12px 16px"><b>{name}</b> <span class="cf-pill gray">{title}</span><p style="font-size:.82rem;color:var(--muted);margin:4px 0 0">{desc}</p></div>')
            with c2:
                if st.button("입장", key=f"st_{uname}", type="primary"):
                    if do_login(uname, role):
                        go("console")
    footer()


def signup_page() -> None:
    html('''<div class="cf-sec"><div class="cf-wrap" style="max-width:560px">
      <div class="cf-sec-head"><div class="eyebrow">SIGN UP</div><h2>회원가입</h2>
      <p>실제로 계정이 만들어집니다 — 인가 서버 원장에 해시로만 저장되고, 바로 로그인해 주문까지 할 수 있습니다.</p></div></div></div>''')
    with st.form("signup_form"):
        idv = st.text_input("아이디", placeholder="영문 소문자·숫자·._- 3~20자")
        pw1 = st.text_input("비밀번호 (8자 이상)", type="password")
        pw2 = st.text_input("비밀번호 확인", type="password")
        name = st.text_input("이름")
        budget = st.number_input("창업 예산(만 원)", min_value=1000, max_value=200000, value=10000, step=500)
        concept = st.selectbox("희망 컨셉", ["테이크아웃", "브런치 카페", "디저트 카페", "스터디 카페"])
        zones = st.multiselect("희망 권역(복수 선택)", ["도심", "서부", "동부", "경기", "인천"])
        ok = st.form_submit_button("가입하고 시작하기", type="primary")
    if ok:
        if pw1 != pw2:
            st.error("비밀번호가 서로 다릅니다")
        elif len(pw1) < 8:
            st.error("비밀번호는 8자 이상이어야 합니다")
        else:
            try:
                r = httpx.post(f"{API}/signup", json={"username": idv.strip().lower(), "password": pw1, "name": name.strip(),
                                                      "budget": int(budget), "concept": concept, "hope_zones": zones}, timeout=10)
                if r.status_code == 200:
                    st.success(f"가입 완료 — {r.json()['name']}님, 로그인합니다")
                    if do_login(idv.strip().lower(), "customer", password=pw1):
                        go("explore")
                else:
                    detail = r.json().get("detail", {})
                    st.error("가입 실패 — " + (detail.get("error_description", str(detail)) if isinstance(detail, dict) else str(detail)))
            except httpx.HTTPError as e:
                st.error(f"서버 연결 실패 — {e}")
    if st.button("← 로그인으로"):
        go("login")
    footer()


# ======================================================================= 라우터
from cf_pages import chat_page, explore_page, mypage, progress_page, reports_page, shop_page  # noqa: E402
from cf_staff import auditq_page, console_page, tickets_page  # noqa: E402
from cf_ops import ops_page  # noqa: E402


def anon_nav() -> None:
    """비로그인 헤더의 우측 버튼 — html 앵커는 Streamlit 액션을 못 부르므로 버튼으로."""
    cols = st.columns([6.4, 1.2, 1.5])
    with cols[1]:
        if st.button("로그인", key="top_login"):
            go("login")
    with cols[2]:
        if st.button("무료로 시작하기", key="top_signup", type="primary"):
            go("signup")


def router() -> None:
    header()
    if not ss.user:
        if ss.page == "login":
            login_page()
        elif ss.page == "signup":
            signup_page()
        else:
            anon_nav()
            landing()
        return
    role = ss.user["role"]
    page = ss.page or ("explore" if role == "customer" else "console")
    if role == "customer":
        {"explore": explore_page, "shop": shop_page, "progress": progress_page, "reports": reports_page,
         "chat": chat_page, "mypage": mypage}.get(page, explore_page)()
    else:
        {"console": console_page, "auditq": auditq_page, "tickets": tickets_page, "ops": ops_page}.get(page, console_page)()


if ss.user and ss.page in ("landing", "login", "signup"):
    ss.page = "explore" if ss.user["role"] == "customer" else "console"
router()


