/** cafepick Tailwind 설정 — Streamlit 위에 얹으므로 preflight(전역 리셋)는 끄고, ui/*.py 의 클래스만 생성한다.
 *  빌드: npm run build:css  →  ui/tailwind.css (커밋 대상)
 *  주의: 클래스 이름은 파이썬 문자열에 '완전한 형태'로 써야 스캔된다(f"bg-{tone}" 같은 조합 금지). */
module.exports = {
  content: ["./ui/**/*.py"],
  corePlugins: { preflight: false, container: false },
  theme: {
    extend: {
      colors: {
        espresso: "#2b2118",
        bean: "#4a3524",
        roast: "#6b4c30",
        caramel: { DEFAULT: "#c0824a", dark: "#a5692f", light: "#e9b98a" },
        latte: "#e8dcc8",
        foam: "#f5efe4",
        cream: "#faf6f0",
        paper: "#fffdf9",
        ink: "#241d15",
        muted: "#7a6c5c",
        line: "#e7dccb",
        leaf: { DEFAULT: "#2e7d4f", soft: "#e2f1e7" },
        berry: { DEFAULT: "#b3402e", soft: "#f8e1dc" },
        honey: { DEFAULT: "#b57d18", soft: "#f7ecd4" },
        sky: { DEFAULT: "#2f5e8f", soft: "#e0eaf5" },
        board: "#1f2a24",
      },
      fontFamily: {
        sans: ['"Pretendard Variable"', "Pretendard", "-apple-system", "system-ui", "sans-serif"],
        serif: ['"Noto Serif KR"', "serif"],
        pen: ['"Nanum Pen Script"', "cursive"],
        mono: ['"Nanum Gothic Coding"', "ui-monospace", "monospace"],
      },
      boxShadow: {
        soft: "0 2px 14px rgba(43,33,24,.08)",
        lift: "0 14px 40px -12px rgba(43,33,24,.28)",
      },
      maxWidth: { site: "1200px" },
    },
  },
};
