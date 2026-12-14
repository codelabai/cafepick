"""라이브에서 을지로입구 점포 카드의 판매자 표기가 '카페픽 직영'인지(카픽 잔재 없는지) 확인."""
import sys, time
from playwright.sync_api import sync_playwright

APP_URL = "https://cafepick.streamlit.app/~/+/"

def body_txt(f):
    try:
        return (f.evaluate("() => document.body ? document.body.innerText : ''") or "").replace("\n", " ")
    except Exception:
        return ""

with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1400, "height": 950})
    pg.goto(APP_URL, wait_until="domcontentloaded", timeout=180000)
    t0 = time.time()

    # 로그인 화면까지 (콜드 부팅·데이터 재생성 대비해 넉넉히)
    btn_frame = None
    started = False
    for i in range(50):
        pg.wait_for_timeout(8000)
        for f in pg.frames:
            txt = body_txt(f)
            if "Traceback" in txt or "ModuleNotFoundError" in txt:
                print("!! 부팅 오류:", txt[:200]); br.close(); sys.exit(1)
            try:
                labels = [b for b in f.locator("button").all_inner_texts()]
            except Exception:
                labels = []
            if not started and any("상권 둘러보기" in b or b.strip() == "로그인" for b in labels):
                target = "상권 둘러보기" if any("상권 둘러보기" in b for b in labels) else "로그인"
                f.get_by_role("button").filter(has_text=target).first.click()
                started = True
                print(f"랜딩 렌더 ({time.time()-t0:.0f}초)")
                break
            if started and any("입장" in b for b in labels):
                btn_frame = f; break
        if btn_frame:
            print(f"로그인 화면 ({time.time()-t0:.0f}초)"); break
    if not btn_frame:
        print("!! 로그인 화면 안 뜸"); pg.screenshot(path="_tmp_probe_fail.png"); br.close(); sys.exit(1)

    btn_frame.get_by_role("button").filter(has_text="입장").first.click()
    ok = False
    for _ in range(20):
        pg.wait_for_timeout(8000)
        txt = "".join(body_txt(f) for f in pg.frames)
        if "상권 탐색" in txt and "점포" in txt:
            ok = True; print(f"상권 탐색 진입 ({time.time()-t0:.0f}초)"); break
    if not ok:
        print("!! 상권 탐색 진입 실패"); pg.screenshot(path="_tmp_probe_fail.png"); br.close(); sys.exit(1)

    # 을지로 검색 → 상세 진입
    for f in pg.frames:
        try:
            inp = f.locator("input[type='text']")
            if inp.count() > 0:
                inp.first.fill("을지로")
                break
        except Exception:
            pass
    pg.wait_for_timeout(4000)
    clicked = False
    for f in pg.frames:
        try:
            btns = f.get_by_role("button").filter(has_text="곳 보기")
            if btns.count() > 0:
                btns.first.click(); clicked = True; print("을지로입구 상세 진입"); break
        except Exception:
            pass
    if not clicked:
        print("!! 상세 진입 버튼 없음"); pg.screenshot(path="_tmp_probe_fail.png"); br.close(); sys.exit(1)

    pg.wait_for_timeout(9000)
    txt = "".join(body_txt(f) for f in pg.frames)
    pg.screenshot(path="_tmp_probe_detail.png")
    br.close()
    has_new = "카페픽 직영" in txt
    has_old = "카픽 직영" in txt or ("카픽" in txt.replace("카페픽", ""))
    print(f"카페픽 직영 표기: {has_new} | 카픽 잔재: {has_old}")
    print("===== 결과:", "통과" if has_new and not has_old else "실패", "=====")
    sys.exit(0 if has_new and not has_old else 1)
