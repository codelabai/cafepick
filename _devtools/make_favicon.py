"""cafepick 파비콘 생성(실행: python _devtools/make_favicon.py → ui/favicon.png) — 상단바 로고와 같은 카라멜 둥근 사각형 + 흰 커피잔 + 김. 4배로 그린 뒤 축소해 가장자리를 부드럽게."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
CARAMEL, ESPRESSO, CREAM = (192, 130, 74, 255), (43, 33, 24, 255), (255, 253, 249, 255)
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=CARAMEL)

# 컵 몸통(아래가 둥근 사다리꼴) — 가로 260~700, 세로 430~780
d.rounded_rectangle((250, 420, 690, 790), radius=150, fill=CREAM)
d.rectangle((250, 420, 690, 560), fill=CREAM)
# 손잡이
d.ellipse((620, 500, 830, 710), fill=CREAM)
d.ellipse((672, 552, 778, 658), fill=CARAMEL)
d.rectangle((600, 500, 690, 720), fill=CREAM)
# 커피 수면
d.rounded_rectangle((292, 448, 648, 520), radius=36, fill=ESPRESSO)
# 받침
d.rounded_rectangle((190, 818, 830, 878), radius=30, fill=CREAM)
# 김 두 줄(물결)
STEAM = [(0, 330), (28, 270), (0, 210), (28, 150)]
for x0 in (360, 520):
    pts = [(x0 + dx, y) for dx, y in STEAM]
    d.line(pts, fill=CREAM, width=46, joint="curve")
    for x, y in pts:
        d.ellipse((x - 23, y - 23, x + 23, y + 23), fill=CREAM)

im.resize((256, 256), Image.LANCZOS).save(Path(__file__).resolve().parent.parent / "ui" / "favicon.png", optimize=True)
print("ok")
