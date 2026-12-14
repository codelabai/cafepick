"""CAFEPICK 브랜드 자산 생성기 — 심볼 SVG·파비콘 PNG.

심볼: 에스프레소색 타일 위의 커피잔, 김이 체크 표시로 오른다 = "카페 자리를 데이터로 골라(pick) 검증한다".
같은 좌표(64 격자)로 SVG 와 PNG 를 함께 만들어 모양이 어긋나지 않게 한다.
실행: python ui/assets/make_brand.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent
ESPRESSO, CREAM, CARAMEL, LATTE = "#2b2118", "#faf6f0", "#c0824a", "#e9b98a"

TILE_R = 14
CUP_TOP, CUP_MID, CUP_L, CUP_R = 27, 35, 14, 42
HANDLE = (43.5, 36, 6)  # 손잡이 고리: 중심 x, y, 반지름
SAUCER = (10, 51, 48, 55)
CHECK = [(20, 17), (26, 22.5), (37, 10)]


def mark_svg(size: int = 64) -> str:
    r = (CUP_R - CUP_L) / 2
    cup = f"M{CUP_L} {CUP_TOP} H{CUP_R} V{CUP_MID} A{r} {r} 0 0 1 {CUP_L} {CUP_MID} Z"
    hx, hy, hr = HANDLE
    check = " ".join(f"{x},{y}" for x, y in CHECK)
    sx0, sy0, sx1, sy1 = SAUCER
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="{size}" height="{size}">'
            f'<rect width="64" height="64" rx="{TILE_R}" fill="{ESPRESSO}"/>'
            f'<circle cx="{hx}" cy="{hy}" r="{hr}" fill="none" stroke="{CREAM}" stroke-width="3.6"/>'
            f'<path d="{cup}" fill="{CREAM}"/>'
            f'<rect x="{sx0}" y="{sy0}" width="{sx1 - sx0}" height="{sy1 - sy0}" rx="{(sy1 - sy0) / 2}" fill="{CARAMEL}"/>'
            f'<polyline points="{check}" fill="none" stroke="{LATTE}" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/>'
            '</svg>')


def mark_png(size: int) -> Image.Image:
    k = 8 * size / 64
    s = lambda v: v * k  # noqa: E731
    img = Image.new("RGBA", (int(64 * k), int(64 * k)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s(64) - 1, s(64) - 1), radius=s(TILE_R), fill=ESPRESSO)
    hx, hy, hr = HANDLE
    o, i = hr + 1.8, hr - 1.8
    d.ellipse((s(hx - o), s(hy - o), s(hx + o), s(hy + o)), fill=CREAM)
    d.ellipse((s(hx - i), s(hy - i), s(hx + i), s(hy + i)), fill=ESPRESSO)
    r = (CUP_R - CUP_L) / 2
    d.rectangle((s(CUP_L), s(CUP_TOP), s(CUP_R), s(CUP_MID)), fill=CREAM)
    d.pieslice((s(CUP_L), s(CUP_MID - r), s(CUP_R), s(CUP_MID + r)), 0, 180, fill=CREAM)
    sx0, sy0, sx1, sy1 = SAUCER
    d.rounded_rectangle((s(sx0), s(sy0), s(sx1), s(sy1)), radius=s((sy1 - sy0) / 2), fill=CARAMEL)
    d.line([(s(x), s(y)) for x, y in CHECK], fill=LATTE, width=max(1, round(s(4.2))), joint="curve")
    for x, y in (CHECK[0], CHECK[-1]):
        rad = s(4.2) / 2
        d.ellipse((s(x) - rad, s(y) - rad, s(x) + rad, s(y) + rad), fill=LATTE)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    (OUT / "mark.svg").write_text(mark_svg(), encoding="utf-8")
    mark_png(64).save(OUT / "favicon.png")
    mark_png(32).save(OUT / "favicon-32.png")
    mark_png(180).save(OUT / "apple-touch-icon.png")
    mark_png(512).save(OUT / "mark-512.png")
    print("written:", ", ".join(p.name for p in sorted(OUT.glob("*.*")) if p.suffix in (".svg", ".png")))


if __name__ == "__main__":
    main()
