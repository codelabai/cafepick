"""cafepick 라이브(Streamlit Community Cloud) 배포 검증 — 로그인·상권 탐색 스모크.

실행: python validate_cloud.py  (playwright + chromium 필요: pip install playwright && playwright install chromium)

Streamlit Cloud 는 앱을 iframe 안에 렌더링하므로 바깥 문서의 셀렉터·innerText 는 비어 있다 —
모든 프레임을 직접 검사해야 한다. 콜드 부팅(서버 4개 기동 포함)은 수 분 걸릴 수 있어 오래 기다린다.
"""
import sys
import time

from playwright.sync_api import sync_playwright

APP_URL = sys.argv[1] if len(sys.argv) > 1 else "https://cafepick.streamlit.app/~/+/"
LOGIN_WORD = "입장"
# 고객 첫 계정(나도전)으로 입장하면 상권 탐색 화면 — 이 단어들이 보여야 정상
MARKERS = ["상권 탐색", "유동", "광교", "점포"]


def body_txt(f):
    try:
        return (f.evaluate("() => document.body ? document.body.innerText : ''") or "").replace("\n", " ")
    except Exception:
        return ""


def main() -> int:
    print(f"===== cafepick 라이브 검증: {APP_URL} =====", flush=True)
    t0 = time.time()
    with sync_playwright() as p:
        br = p.chromium.launch()
        pg = br.new_page(viewport={"width": 1400, "height": 950})
        pg.goto(APP_URL, wait_until="domcontentloaded", timeout=180000)

        # 1단계: 로그인 버튼이 뜰 때까지 (콜드 부팅은 수 분)
        btn_frame = None
        for i in range(40):  # 최대 40*8 = 320초
            pg.wait_for_timeout(8000)
            for f in pg.frames:
                txt = body_txt(f)
                try:
                    n = len([b for b in f.locator("button").all_inner_texts() if LOGIN_WORD in b])
                except Exception:
                    n = 0
                if "Traceback" in txt or "ModuleNotFoundError" in txt or "ImportError" in txt:
                    print(f"  !! import 오류 감지: {txt[:200]}", flush=True)
                    br.close()
                    return 1
                if n:
                    btn_frame = f
                    break
            if btn_frame:
                print(f"  로그인 화면 렌더 ({time.time() - t0:.0f}초)", flush=True)
                break
            if i % 4 == 3:
                print(f"  … 대기 중 ({time.time() - t0:.0f}초)", flush=True)
        if not btn_frame:
            print("  !! 로그인 화면이 뜨지 않음", flush=True)
            pg.screenshot(path="cloud_cafepick_fail.png")
            br.close()
            return 1

        # 2단계: 첫 계정(나도전)으로 입장 → 상권 탐색 화면
        btn_frame.get_by_role("button").filter(has_text=LOGIN_WORD).first.click()
        ok = False
        for _ in range(20):  # 최대 160초
            pg.wait_for_timeout(8000)
            txt = "".join(body_txt(f) for f in pg.frames)
            if "Traceback" in txt or "ModuleNotFoundError" in txt:
                print(f"  !! 로그인 후 오류: {txt[:200]}", flush=True)
                pg.screenshot(path="cloud_cafepick_error.png")
                br.close()
                return 1
            if any(m in txt for m in MARKERS):
                print(f"  로그인·상권 탐색 정상 ({time.time() - t0:.0f}초) — 표지: {[m for m in MARKERS if m in txt][:3]}", flush=True)
                ok = True
                break
        pg.screenshot(path="cloud_cafepick_ok.png" if ok else "cloud_cafepick_fail.png")
        br.close()
        if not ok:
            print("  !! 로그인 후 화면 미확인", flush=True)
        print(f"===== 결과: {'통과' if ok else '실패'} =====")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
