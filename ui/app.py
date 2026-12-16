"""cafepick 화면 — 커머스형 반응형 웹. (Day020 Streamlit, Day107 클라이언트, Day008 SSE 수신, Day009·010 OAuth/OIDC 클라이언트)

실행: streamlit run ui/app.py --server.port 8571
인가 서버(:8071)·API(:8070)·제휴사 A2A 2곳(:8072·:8073)이 없으면 boot_api() 가 자식 프로세스로 띄운다(Streamlit Cloud 대응).

구조(일반 커머스 웹사이트와 같다)
- 랜딩: 상단바 + 히어로(영수증형 리포트 샘플)·지표 띠·서비스·브루잉 절차·컨셉·메뉴 칠판 요금·FAQ·CTA + 푸터
- 로그인 / 회원가입: 사진 패널 + 폼의 분할 화면. 회원가입은 실제로 계정을 만든다(인가 서버 원장)
- 고객 앱: 상권 탐색 → 상권 상세 → 점포 상세(심화 리포트 주문·결제) · 진행 · 내 리포트 · 물어보기 · 마이페이지
- 직원 콘솔: 분석 라인(컨설턴트 서명) · 품질감사 · 상담 큐 · 운영(추적·Gateway·A2A·커머스·비용·품질·Lake)
디자인: Tailwind 유틸리티(ui/tailwind.css, `npm run build:css` 로 생성) + theme.css(위젯·테마 장식) · Pretendard/Noto Serif KR · Font Awesome · Unsplash.
"""
from __future__ import annotations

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

st.set_page_config(page_title="cafepick · 카페 창업, 데이터로 결정하세요", page_icon=str(Path(__file__).resolve().parent / "favicon.png"),
                   layout="wide")

from cf_client import API, AS_URL, BANK_URL, DEMO, DEMO_PASSWORD, FRANCHISE_URL, go, init_state, login, public, ss  # noqa: E402
from app.buildsig import code_hash  # noqa: E402
from cf_shared import (CONCEPT_IMG, CONCEPTS, IMG, ZONES, cup, esc, flash, footer, html, icon, load_assets, pill,  # noqa: E402
                       topbar, unsplash)

load_assets()


@st.cache_resource
def boot_api(mine: str) -> str:
    """인가 서버·제휴사 2곳·API 가 없으면 uvicorn 자식 프로세스로 띄운다. /health 의 코드 해시가 같을 때만 기존 서버를 쓴다.

    코드 해시(mine)를 캐시 키로 받는다 — Streamlit Cloud 는 푸시를 받으면 프로세스를 재시작하지 않고 화면만 다시 그려서,
    인자 없이 캐시하면 app/ 이 바뀌어도 옛 API 가 계속 돈다.
    """
    import signal
    import subprocess
    import time
    from urllib.parse import urlparse

    url = urlparse(API)
    if url.hostname not in ("localhost", "127.0.0.1") or os.getenv("CF_NO_SPAWN"):
        return "external"

    def build_of(u: str) -> str | None:
        try:
            r = httpx.get(f"{u}/health", timeout=1.5).json()
            if "partner" in r:
                return "partner"
            # 기동 시점 해시(build_at=boot)만 믿는다. 요청 때 해시를 계산하던 옛 서버는 푸시 뒤 디스크의 새 해시를 보고해
            # 재기동되지 않고 옛 코드로 계속 돌았다(2026-12-16 라이브) — 표시가 없으면 'stale' 로 보고 죽인 뒤 새로 띄운다
            return r.get("build") if r.get("build_at") == "boot" else "stale"
        except (httpx.HTTPError, ValueError):
            return None

    def kill_port(port: int) -> None:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, errors="replace").stdout  # 한글 Windows 머리글(cp949) 대비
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


BOOT = boot_api(code_hash(ROOT))
init_state()

CUSTOMERS = [("dojeon", "나도전", "퇴직 후 첫 창업 · 예산 1.5억", "브런치 카페 희망 · 경기"),
             ("sohee", "윤소희", "20대 디저트 창업 · 예산 8천만", "제과제빵 자격 2종"),
             ("gogyeol", "고결", "바리스타 출신 · 예산 6천만", "테이크아웃 전문 · 시프트 매니저 경력")]
STAFF = [("kim.cons", "김모란", "consultant", "도심·서부 인증 창업 컨설턴트", "서울 도심·서부 권역 리포트 검토·서명"),
         ("hong.cons", "홍기흥", "consultant", "동부·경기·인천 수석 컨설턴트", "동부·경기·인천 권역 리포트 검토·서명"),
         ("park.qa", "박미금", "auditor", "품질감사", "비추천·과밀·판독 불가 2차 확인 · 감사 로그(step-up)"),
         ("lee.cs", "이오리", "counselor", "고객상담 매니저", "AI 챗에서 넘어온 상담 연결 처리"),
         ("choi.ops", "최강남", "ops", "플랫폼 운영", "실행 추적 · Gateway · A2A · 커머스 saga · 비용 · 품질")]
CONCEPT_COPY = {"테이크아웃": ("TAKE-OUT", "적은 좌석·빠른 회전. 오피스 아침·점심 피크에 강합니다."),
                "브런치 카페": ("BRUNCH", "식사 겸업. 주말 가족 동선과 넓은 좌석이 필요합니다."),
                "디저트 카페": ("DESSERT", "체류 시간이 깁니다. 주말 오후 피크형 상권에 강합니다."),
                "스페셜티 바": ("SPECIALTY", "원두 경쟁력. 마니아층이 형성된 문화 상권에 강합니다.")}
FAQ = [("수익을 보장해 주나요?", "아니요. cafepick 은 공개 통계와 실사 자료로 계산한 <b>추정치와 그 근거</b>를 드립니다. 리포트의 모든 숫자에는 출처 배지가 붙고, 수익 보장 표현은 검증 단계(critic)에서 걸러집니다."),
       ("결제 후 분석이 반려되면 어떻게 되나요?", "약관 제2조에 따라 컨설턴트가 분석을 반려하거나 발행이 실패하면 결제 대금이 <b>자동으로 전액 환불</b>됩니다. 발행된 이후에는 환불되지 않습니다."),
       ("컨설턴트 서명은 왜 필요한가요?", "AI 초안은 틀릴 수 있습니다. 담당 권역의 인증 창업 컨설턴트가 근거를 검토·서명해야만 발행되고, 비추천·과밀·판독 불가 판정은 품질감사가 한 번 더 확인합니다."),
       ("제휴사에 제 정보가 넘어가나요?", "동의한 견적만, 계약서에 적힌 항목만 전송됩니다. 이름·연락처는 보내지 않으며 제공 내역은 마이페이지에서 항목 단위로 확인할 수 있습니다."),
       ("분석은 얼마나 걸리나요?", "AI 에이전트 8개가 병렬로 수행해 수 초~수십 초 안에 초안이 완성됩니다. 이후 컨설턴트 서명까지 마치면 내 리포트에 도착합니다.")]


# ======================================================================= 랜딩
def landing() -> None:
    ov = public("/public/overview", {}) or {}
    price = int(ov.get("price_won") or 49000)
    with st.container(key="sec-hero"):
        left, right = st.columns([1.12, .88], gap="large", vertical_alignment="center")
        with left:
            html(f'''<div class="text-white">
              <span class="cf-pill bg-white/10 text-caramel-light ring-1 ring-white/15">{icon("mug-hot")}CAFE STARTUP INTELLIGENCE</span>
              <h1 class="mt-5 font-serif text-[2.1rem] font-black leading-[1.22] tracking-tight text-white sm:text-5xl lg:text-[3.6rem]">
                카페 창업,<br><span class="text-caramel-light">감</span>이 아니라 <span class="text-caramel-light">데이터</span>로.</h1>
              <p class="mt-5 max-w-xl text-[1.02rem] leading-8 text-[#dccdb9]">유동인구 · 임대료 부담 · 경쟁 밀도 · 소비 지수를 AI 에이전트가 수집해
                손익분기점까지 계산하고, <b class="text-white">인증 창업 컨설턴트가 서명</b>해야만 발행되는 심화 리포트.
                분석이 반려되면 결제 대금은 자동으로 전액 환불됩니다.</p></div>''')
            with st.container(key="hero-cta", horizontal=True):
                if st.button("상권 둘러보기", type="primary", key="hero_go", icon=":material/storefront:"):
                    go("login")
                if st.button("무료로 시작하기", key="hero_signup", icon=":material/arrow_forward:", icon_position="right"):
                    go("signup")
            html(f'''<div class="mt-6 grid max-w-xl grid-cols-2 gap-4 border-t border-white/15 pt-6 sm:grid-cols-4">
              <div><b class="block font-serif text-2xl font-black text-[#f3d9b8]">{ov.get("districts", 12)}</b><span class="text-[.76rem] text-[#c4b39e]">분석 상권</span></div>
              <div><b class="block font-serif text-2xl font-black text-[#f3d9b8]">{ov.get("shops", 18)}</b><span class="text-[.76rem] text-[#c4b39e]">등록 점포</span></div>
              <div><b class="block font-serif text-2xl font-black text-[#f3d9b8]">{ov.get("agents", 8)}</b><span class="text-[.76rem] text-[#c4b39e]">AI 에이전트</span></div>
              <div><b class="block font-serif text-2xl font-black text-[#f3d9b8]">100%</b><span class="text-[.76rem] text-[#c4b39e]">서명 후 발행</span></div></div>''')
        with right:
            html(f'''<div class="cf-receipt-wrap"><div class="cf-receipt">
              <div class="text-center"><div class="font-sans text-lg font-black tracking-[.3em] text-espresso">{icon("mug-hot")} CAFEPICK</div>
                <div class="mt-1 text-[.7rem] text-muted">심화 리포트 영수증 · SAMPLE</div></div>
              <div class="dash"></div>
              <div class="row"><span>ORDER</span><span class="lead"></span><b>#SH-1001</b></div>
              <div class="row"><span>상권</span><span class="lead"></span><span>광교 신도시 18평</span></div>
              <div class="row"><span>컨셉</span><span class="lead"></span><span>브런치 카페</span></div>
              <div class="dash"></div>
              <div class="row"><span>예상 판매</span><span class="lead"></span><b>47잔/일</b></div>
              <div class="row"><span>손익분기</span><span class="lead"></span><b>29잔/일</b></div>
              <div class="row"><span>예상 월손익</span><span class="lead"></span><b class="text-leaf">+311만 원</b></div>
              <div class="dash"></div>
              <div class="flex items-center gap-3">{cup(87)}<div><b class="font-sans text-4xl font-black text-espresso">87</b><span class="text-sm">점</span>
                <div class="text-[.74rem] font-bold text-honey">조건부 추천</div></div>
                <div class="cf-stamp"><span>인증 컨설턴트</span><b>서명</b><span>품질감사 확인</span></div></div>
              <div class="mt-3 rounded-md bg-honey-soft px-2.5 py-1.5 text-[.72rem] text-honey">{icon("triangle-exclamation", "mr-1")}실사 3쪽 판독 불가 — 원본 확인 조건</div>
              <div class="dash"></div>
              <div class="cf-barcode"></div>
              <div class="mt-1.5 text-center text-[.66rem] tracking-[.2em] text-muted">THANK YOU · 추정치이며 수익을 보장하지 않습니다</div>
            </div></div>''')

    ticker = ["유동인구 곡선", "임대료 부담률", "반경 300m 카페 밀도", "소비 지수", "손익분기점(잔/일)", "실사 보고서 OCR", "중개사 주장 대조",
              "컨설턴트 서명", "품질감사 2차", "반려 시 전액 환불"]
    items = "".join(f'<span class="inline-flex items-center gap-2.5">{icon("mug-saucer", "text-caramel")}{t}</span>' for t in ticker * 2)
    html(f'<div class="border-b border-line bg-paper py-4 text-[.92rem] font-semibold text-bean"><div class="cf-marquee"><div class="track">{items}</div></div></div>')

    html(f'''<section id="features" class="cf-section">
      <div class="mx-auto max-w-2xl text-center"><div class="cf-eyebrow">WHY CAFEPICK</div>
        <h2 class="cf-title mt-3 text-[1.75rem] md:text-[2.4rem]">창업 실패의 이유는 대부분 입지입니다</h2>
        <p class="mt-4 text-muted">감에 의존한 입지 선택, 중개사의 장밋빛 설명, 읽기 어려운 통계.<br class="hidden md:block">
          cafepick 은 데이터를 모아 사람이 검증한 결론만 드립니다.</p></div>
      <div class="mt-12 grid gap-4 md:grid-cols-2 lg:grid-cols-4 lg:grid-rows-2">
        <div class="relative min-h-[300px] overflow-hidden rounded-3xl md:col-span-2 lg:row-span-2">
          <img src="{unsplash(IMG["bento"], 1100, 900)}" alt="라테 아트" class="absolute inset-0 h-full w-full object-cover" loading="lazy">
          <div class="absolute inset-0 bg-gradient-to-t from-espresso via-espresso/50 to-transparent"></div>
          <div class="absolute bottom-0 p-7 text-white"><span class="cf-pill bg-caramel text-white">{icon("chart-line")}손익 시뮬레이션</span>
            <h3 class="mt-3 font-serif text-2xl font-bold">하루 몇 잔을 팔아야 남을까?</h3>
            <p class="mt-2 max-w-md text-sm leading-7 text-[#e8dccb]">유동인구 × 컨셉 포착률 × 가시성으로 하루 판매량을 추정하고,
              고정비·재료비를 반영한 월손익과 손익분기점(잔/일)을 계산합니다.</p></div></div>
        <div class="cf-card cf-card-hover"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-caramel/15 text-caramel-dark">{icon("store")}</span>
          <h3 class="mt-4 font-bold text-espresso">경쟁·밀도 분석</h3><p class="mt-2 text-sm leading-7 text-muted">반경 300m 카페 수와 상권 유형으로 밀도를 판정합니다. 과밀 상권의 '성업 중'은 치열한 경쟁의 다른 말입니다.</p></div>
        <div class="cf-card cf-card-hover"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-caramel/15 text-caramel-dark">{icon("signature")}</span>
          <h3 class="mt-4 font-bold text-espresso">컨설턴트 서명제</h3><p class="mt-2 text-sm leading-7 text-muted">AI 가 쓰고 인증 창업 컨설턴트가 서명합니다. 서명 없는 리포트는 발행되지 않습니다.</p></div>
        <div class="cf-card cf-card-hover"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-caramel/15 text-caramel-dark">{icon("magnifying-glass-chart")}</span>
          <h3 class="mt-4 font-bold text-espresso">실사·중개사 대조</h3><p class="mt-2 text-sm leading-7 text-muted">점포 실사 보고서를 판독하고, 중개사 설명은 '주장'으로 분리해 데이터와 대조합니다.</p></div>
        <div class="cf-card cf-card-hover"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-leaf-soft text-leaf">{icon("rotate-left")}</span>
          <h3 class="mt-4 font-bold text-espresso">반려 시 전액 환불</h3><p class="mt-2 text-sm leading-7 text-muted">분석이 반려되거나 발행이 실패하면 결제 대금이 자동으로 전액 환불됩니다.</p></div>
      </div></section>''')

    steps = [("store", "STEP 01", "원두 고르듯, 점포 고르기", "상권 탐색에서 유동인구·밀도·트렌드를 비교하고 마음에 드는 점포를 고릅니다. 둘러보기는 무료입니다."),
             ("gears", "STEP 02", "8개 에이전트가 추출", "실사 보고서 판독·상권 분석·손익 시뮬레이션·제휴 견적을 AI 에이전트가 병렬로 수행합니다."),
             ("signature", "STEP 03", "컨설턴트의 테이스팅", "근거·고지 검증(critic)을 거친 초안을 담당 권역 컨설턴트가 검토·서명합니다. 필요하면 재작성·반려합니다."),
             ("mug-hot", "STEP 04", "따뜻하게 서빙", "서명된 리포트만 내 함에 도착합니다. 반려되면 약관대로 결제 대금이 자동 환불됩니다.")]
    cards = "".join(f'''<div class="relative text-center"><span class="relative z-[1] mx-auto flex h-[68px] w-[68px] items-center justify-center rounded-full border-4 border-cream bg-espresso text-xl text-caramel-light shadow-lift">{icon(ic)}</span>
        <div class="mt-4 text-[.7rem] font-bold tracking-[.2em] text-caramel-dark">{no}</div><h3 class="mt-1 font-serif text-lg font-bold text-espresso">{t}</h3>
        <p class="mx-auto mt-2 max-w-[260px] text-sm leading-7 text-muted">{d}</p></div>''' for ic, no, t, d in steps)
    html(f'''<div class="bg-paper"><section id="how" class="cf-section">
      <div class="mx-auto max-w-2xl text-center"><div class="cf-eyebrow">HOW IT WORKS</div>
        <h2 class="cf-title mt-3 text-[1.75rem] md:text-[2.4rem]">주문에서 서명까지, 한 잔의 브루잉처럼</h2></div>
      <div class="cf-brew mt-14 grid gap-10 sm:grid-cols-2 lg:grid-cols-4">{cards}</div></section></div>''')

    concept_cards = "".join(f'''<div class="group relative h-[340px] overflow-hidden rounded-3xl shadow-soft">
        <img src="{unsplash(CONCEPT_IMG[c], 700, 900)}" alt="{c}" class="absolute inset-0 h-full w-full object-cover transition duration-500 group-hover:scale-105" loading="lazy">
        <div class="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent"></div>
        <div class="absolute bottom-0 p-6 text-white"><div class="text-[.68rem] font-bold tracking-[.25em] text-caramel-light">{CONCEPT_COPY[c][0]}</div>
          <h3 class="mt-1 font-serif text-xl font-bold">{c}</h3><p class="mt-2 text-[.83rem] leading-6 text-[#e5d9c8]">{CONCEPT_COPY[c][1]}</p></div></div>''' for c in CONCEPTS)
    html(f'''<section id="concepts" class="cf-section">
      <div class="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
        <div class="max-w-xl"><div class="cf-eyebrow">CONCEPT FIT</div>
          <h2 class="cf-title mt-3 text-[1.75rem] md:text-[2.4rem]">같은 점포도, 컨셉이 바뀌면<br>점수가 바뀝니다</h2></div>
        <div class="cf-card max-w-sm !p-4 text-sm"><div class="font-bold text-espresso">{icon("lightbulb", "mr-1.5 text-caramel")}을지로 SH-1003 실측</div>
          <div class="mt-2 flex items-center justify-between"><span>테이크아웃</span>{pill("창업 추천 82점", "green")}</div>
          <div class="mt-1.5 flex items-center justify-between"><span>디저트 카페</span>{pill("창업 비추천 57점", "red")}</div></div></div>
      <div class="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{concept_cards}</div></section>''')

    menu = ["상권 통계 · 유동인구 곡선 · 소비 지수", "손익 시뮬레이션 · 손익분기점 · 초기 투자비", "점포 실사 보고서 판독(스캔 OCR)",
            "중개사 주장과 데이터의 대조", "인증 창업 컨설턴트 서명 · 필요시 품질감사", "제휴 견적(선택) — 다온은행 · 모카빈"]
    menu_html = "".join(f'<li class="flex items-center gap-3 py-1.5">{icon("check", "text-caramel-light")}<span>{m}</span></li>' for m in menu)
    html(f'''<div class="bg-foam"><section id="pricing" class="cf-section">
      <div class="mx-auto max-w-2xl text-center"><div class="cf-eyebrow">PRICING</div>
        <h2 class="cf-title mt-3 text-[1.75rem] md:text-[2.4rem]">오늘의 메뉴는 단 하나</h2>
        <p class="mt-4 text-muted">창업에 수천만 원을 걸기 전, 입지 검증에 쓰는 가장 작은 비용.</p></div>
      <div class="mx-auto mt-12 grid max-w-5xl items-stretch gap-6 lg:grid-cols-[1.25fr_1fr]">
        <div class="cf-board px-7 py-8 md:px-10">
          <div class="chalk text-center text-5xl leading-none text-caramel-light">Today's Menu</div>
          <div class="mt-6 flex items-end gap-3"><span class="chalk text-[2.1rem] leading-none">심화 리포트</span><span class="leader"></span>
            <span class="chalk text-[2.6rem] leading-none text-white">{price:,}<small class="text-2xl"> 원</small></span></div>
          <div class="chalk mt-1 text-right text-xl text-[#cfc6b6]">점포 1곳 기준 · 부가세 포함</div>
          <ul class="mt-6 border-t border-dashed border-white/25 pt-5 text-[.92rem] text-[#ece5d8]">{menu_html}</ul>
          <div class="chalk mt-5 text-center text-2xl text-[#e6a99e]">※ 수익 보장은 없습니다 — 추정치와 근거를 드릴 뿐!</div></div>
        <div class="flex flex-col gap-4">
          <div class="cf-card flex-1"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-leaf-soft text-leaf">{icon("shield-heart")}</span>
            <h3 class="mt-4 font-bold text-espresso">반려 시 100% 자동 환불</h3>
            <p class="mt-2 text-sm leading-7 text-muted"><b class="text-bean">약관 제2조.</b> 컨설턴트가 분석을 반려하거나 발행이 실패하면 전액 자동 환불됩니다.
              리포트가 발행된 후에는 환불되지 않습니다.</p></div>
          <div class="cf-card flex-1"><span class="flex h-11 w-11 items-center justify-center rounded-xl bg-sky-soft text-sky">{icon("handshake")}</span>
            <h3 class="mt-4 font-bold text-espresso">제휴 견적은 동의할 때만</h3>
            <p class="mt-2 text-sm leading-7 text-muted">다온은행 창업자금·모카빈 가맹 견적은 선택입니다. 계약상 항목만 전송되며, 카페픽은 제휴사 연결로 수수료를 받습니다.</p></div>
        </div></div></section></div>''')

    faq = "".join(f'''<details class="group py-1"><summary class="flex items-center justify-between gap-4 py-4 text-[1rem] font-bold text-espresso">
        <span>{q}</span>{icon("plus", "text-caramel")}</summary><p class="pb-5 pr-8 text-sm leading-7 text-muted">{a}</p></details>''' for q, a in FAQ)
    html(f'''<section id="faq" class="cf-section"><div class="grid gap-10 lg:grid-cols-[1fr_1.6fr]">
      <div><div class="cf-eyebrow">FAQ</div><h2 class="cf-title mt-3 text-[1.75rem] md:text-[2.4rem]">자주 묻는 질문</h2>
        <p class="mt-4 text-muted">더 궁금한 점은 로그인 후 '물어보기'에서 AI 상담 또는 상담원 연결로 해결하세요.</p></div>
      <div class="cf-faq">{faq}</div></div></section>''')

    with st.container(key="sec-cta"):
        html('''<div class="mx-auto max-w-2xl text-center text-white"><h2 class="font-serif text-[1.7rem] font-bold text-white md:text-4xl">
          계약서에 도장 찍기 전에,<br>데이터 한 잔 하고 가세요.</h2>
          <p class="mt-4 text-[#dccdb9]">가입은 무료이고, 상권 둘러보기에는 비용이 들지 않습니다.</p></div>''')
        with st.container(key="cta-btns", horizontal=True):
            if st.button("무료로 시작하기", type="primary", key="cta_signup", icon=":material/rocket_launch:"):
                go("signup")
            if st.button("시연 계정으로 로그인", key="cta_login"):
                go("login")


# ======================================================================= 인증 페이지
def auth_visual(photo: str, eyebrow: str, quote: str, sub: str) -> None:
    html(f'''<div class="relative hidden min-h-[640px] overflow-hidden rounded-[28px] shadow-lift md:block">
      <img src="{unsplash(photo, 1000, 1300)}" alt="" class="absolute inset-0 h-full w-full object-cover">
      <div class="absolute inset-0 bg-gradient-to-t from-espresso via-espresso/40 to-espresso/10"></div>
      <div class="absolute left-8 top-8">{pill("cafepick", "glass", "mug-hot")}</div>
      <div class="absolute bottom-0 p-9 text-white"><div class="text-[.7rem] font-bold tracking-[.25em] text-caramel-light">{eyebrow}</div>
        <p class="mt-3 font-serif text-[1.65rem] font-bold leading-snug">{quote}</p><p class="mt-3 text-sm leading-7 text-[#e5d9c8]">{sub}</p></div></div>''')


def auth_head(eyebrow: str, title: str, desc: str) -> None:
    html(f'''<div class="pb-1"><div class="cf-eyebrow">{eyebrow}</div><h1 class="cf-title mt-2 text-[2rem]">{title}</h1>
      <p class="mt-2 text-sm text-muted">{desc}</p></div>''')


def account_row(key: str, name: str, badge: str, desc: str, btn_key: str) -> bool:
    """시연 계정 한 줄 — 카드 안에 '입장' 버튼이 같이 들어간다."""
    with st.container(key=f"acct-{key}", horizontal=True, vertical_alignment="center"):
        html(f'''<div class="flex items-center gap-3"><span class="flex h-10 w-10 flex-none items-center justify-center rounded-full bg-foam font-bold text-caramel-dark">{esc(name[:1])}</span>
          <div class="min-w-0 leading-snug"><div class="flex flex-wrap items-center gap-1.5"><b class="text-espresso">{esc(name)}</b>{pill(badge, "caramel")}</div>
          <div class="truncate text-[.78rem] text-muted">{esc(desc)}</div></div></div>''')
        return st.button("입장", key=btn_key, type="primary", icon=":material/login:")


def login_page() -> None:
    """고객 로그인. 임직원은 입구가 다른 '임직원 출입' 화면(?entry=desk)으로 간다 — 인가 서버가 다른 입구의 계정을 거부한다.
    시연 모드(DEMO_LOGIN, 기본 켜짐)에서만 시연 계정 목록이 펼침 칸에 보인다 — 목록 버튼도 같은 로그인 경로를 탄다."""
    if ss.get("notice"):
        st.warning(ss.pop("notice"), icon=":material/schedule:")
    with st.container(key="pg-auth"):
        vis, form = st.columns([1, 1.08], gap="large")
        with vis:
            auth_visual(IMG["login"], "WELCOME BACK", "좋은 자리는<br>데이터가 먼저 압니다.", "인가 코드 + PKCE(S256) + OIDC 로 안전하게 로그인합니다.")
        with form:
            auth_head("SIGN IN", "고객 로그인", "가입한 아이디로 로그인하세요." + (f" 지금은 시연 모드라 시연 계정으로 바로 들어갈 수 있어요(비밀번호 {DEMO_PASSWORD})." if DEMO else ""))
            login_form("app")
            if DEMO:
                demo_accounts("app")
            html('<div class="mt-2 rounded-xl bg-foam px-4 py-2.5 text-[.8rem] leading-6 text-muted">'
                 f'{icon("id-badge", "mr-1.5")}임직원(컨설턴트·품질감사·상담·운영)은 입구가 다른 <b>임직원 출입</b> 화면에서 로그인합니다. '
                 '고객 계정은 그곳에서, 임직원 계정은 여기서 로그인되지 않아요.</div>')
            with st.container(horizontal=True):
                if st.button("아직 회원이 아니신가요? 회원가입", key="to_signup", type="tertiary", icon=":material/person_add:"):
                    go("signup")
                if st.button("임직원 출입 화면으로", key="to_desk", type="tertiary", icon=":material/badge:"):
                    st.query_params["entry"] = "desk"
                    st.rerun()
    footer()


def login_form(entry: str) -> None:
    with st.form(f"login_{entry}", border=False):
        uid = st.text_input("아이디", key=f"uid_{entry}", placeholder="영문 소문자 3~20자" if entry == "app" else "kim.cons", icon=":material/person:")
        pw = st.text_input("비밀번호", key=f"pw_{entry}", type="password", icon=":material/lock:")
        if st.form_submit_button("로그인", type="primary", width="stretch") and login(uid.strip().lower(), pw, entry):
            go("explore" if entry == "app" else "console")


def demo_accounts(entry: str) -> None:
    """시연 모드 전용 — 실제 서비스에는 없는 계정 목록. 버튼은 시연 비밀번호로 같은 로그인 경로를 탄다."""
    rows = CUSTOMERS if entry == "app" else STAFF
    with st.expander(f"시연 계정 {len(rows)}개 — 시연 모드에서만 보여요", icon=":material/science:", expanded=entry == "desk"):
        html(f'<div class="text-[.76rem] text-muted">비밀번호는 모두 <code class="rounded bg-white/70 px-1.5 font-mono">{esc(DEMO_PASSWORD)}</code> · 상용 화면에는 이 목록이 없어요(DEMO_LOGIN=0)</div>')
        if entry == "app":
            for uname, name, desc, extra in CUSTOMERS:
                if account_row(uname, name, "고객", f"{desc} · {extra}", f"in_{uname}") and login(uname, DEMO_PASSWORD, entry):
                    go("explore")
        else:
            for uname, name, role, title, desc in STAFF:
                if account_row(uname, name, title, desc, f"in_{uname}") and login(uname, DEMO_PASSWORD, entry):
                    go("console")


def desk_login() -> None:
    """임직원 전용 출입 화면(?entry=desk). 상용에서는 별도 도메인·사내 SSO·2단계 인증·사내망 제한이 붙는 자리다(docs/06 상용 전환)."""
    with st.container(key="pg-auth"):
        vis, form = st.columns([1, 1.08], gap="large")
        with vis:
            auth_visual(IMG["login"], "STAFF ONLY", "분석 라인으로<br>출근합니다.",
                        "임직원 전용 입구입니다. 고객 계정은 쓸 수 없고, 감사 로그·운영 관리는 비밀번호를 다시 입력해야 10분간 열립니다.")
        with form:
            auth_head("STAFF SIGN IN", "임직원 출입", "컨설턴트 · 품질감사 · 상담 · 운영 계정으로 로그인하세요.")
            login_form("desk")
            if DEMO:
                demo_accounts("desk")
            html('<div class="mt-2 rounded-xl bg-foam px-4 py-2.5 text-[.8rem] leading-6 text-muted">'
                 f'{icon("circle-info", "mr-1.5")}로그인 5회 연속 실패 시 5분 잠금 · 상용 전환 시 사내 SSO(OIDC)·2단계 인증·사내망 접속 제한을 더합니다.</div>')
            if st.button("고객 화면으로 돌아가기", key="to_app", type="tertiary", icon=":material/arrow_back:"):
                st.query_params.clear()
                st.rerun()
    footer()


def signup_page() -> None:
    with st.container(key="pg-auth"):
        vis, form = st.columns([1, 1.08], gap="large")
        with vis:
            auth_visual(IMG["signup"], "JOIN CAFEPICK", "첫 카페의 첫 잔,<br>함께 계산해 드릴게요.", "가입은 무료입니다. 비밀번호는 인가 서버 원장에 해시로만 저장됩니다.")
        with form:
            auth_head("SIGN UP", "회원가입", "실제로 계정이 만들어지고, 바로 로그인해 주문까지 할 수 있습니다.")
            with st.form("signup_form", border=False):
                c1, c2 = st.columns(2)
                idv = c1.text_input("아이디", placeholder="영문 소문자·숫자·._- 3~20자", icon=":material/person:")
                name = c2.text_input("이름", placeholder="2~20자", icon=":material/badge:")
                c3, c4 = st.columns(2)
                pw1 = c3.text_input("비밀번호 (8자 이상)", type="password", icon=":material/lock:")
                pw2 = c4.text_input("비밀번호 확인", type="password", icon=":material/lock:")
                c5, c6 = st.columns(2)
                budget = c5.number_input("창업 예산(만 원)", min_value=1000, max_value=200000, value=10000, step=500)
                concept = c6.selectbox("희망 컨셉", CONCEPTS)
                zones = st.multiselect("희망 권역(복수 선택)", ZONES, placeholder="권역을 선택하세요")
                ok = st.form_submit_button("가입하고 시작하기", type="primary", width="stretch", icon=":material/rocket_launch:")
            if ok:
                uid = idv.strip().lower()
                if pw1 != pw2:
                    st.error("비밀번호가 서로 다릅니다")
                elif len(pw1) < 8:
                    st.error("비밀번호는 8자 이상이어야 합니다")
                elif len(name.strip()) < 2:
                    st.error("이름을 2자 이상 입력하세요")
                else:
                    try:
                        r = httpx.post(f"{API}/signup", json={"username": uid, "password": pw1, "name": name.strip(),
                                                              "budget": int(budget), "concept": concept, "hope_zones": zones}, timeout=10)
                        if r.status_code == 200:
                            st.success(f"가입 완료 — {r.json()['name']}님, 로그인합니다")
                            if login(uid, pw1, "app"):
                                go("explore")
                        else:
                            detail = r.json().get("detail", {})
                            if isinstance(detail, list):    # pydantic 검증 오류(아이디 형식 등)
                                detail = "입력 형식을 확인하세요 — " + ", ".join(str(e.get("loc", ["", ""])[-1]) for e in detail)
                            st.error("가입 실패 — " + (detail.get("error_description", str(detail)) if isinstance(detail, dict) else str(detail)))
                    except httpx.HTTPError as e:
                        st.error(f"서버 연결 실패 — {e}")
            if st.button("이미 계정이 있으신가요? 로그인", key="to_login", type="tertiary", icon=":material/login:"):
                go("login")
    footer()


# ======================================================================= 라우터
from cf_pages import chat_page, explore_page, mypage, progress_page, reports_page, shop_page  # noqa: E402
from cf_staff import auditq_page, console_page, tickets_page  # noqa: E402
from cf_ops import ops_page  # noqa: E402

CUSTOMER_PAGES = {"explore": explore_page, "shop": shop_page, "progress": progress_page, "reports": reports_page,
                  "chat": chat_page, "mypage": mypage}
STAFF_PAGES = {"console": console_page, "auditq": auditq_page, "tickets": tickets_page, "ops": ops_page}


def router() -> None:
    if ss.user and ss.page in ("landing", "login", "signup"):
        ss.page = "explore" if ss.user["role"] == "customer" else "console"
    topbar()
    if not ss.user:
        if st.query_params.get("entry") == "desk":   # 임직원 출입 화면은 입구(주소)가 따로다
            desk_login()
        else:
            {"login": login_page, "signup": signup_page}.get(ss.page, lambda: (landing(), footer()))()
        return
    pages = CUSTOMER_PAGES if ss.user["role"] == "customer" else STAFF_PAGES
    with st.container(key="pg-app"):
        flash()
        pages.get(ss.page, next(iter(pages.values())))()


router()
