"""엔티티·관계 추출기. (Day036 GraphRAG 1)

모의 모드의 추출기는 규칙 기반이다. 문서 종류별로 문장 패턴에서 관계를 뽑고, 근거 청크 id 를 붙인다.
실제 LLM 추출로 바꾸면 이 함수가 '프롬프트 + JSON 출력'으로 대체되고, 그 뒤의 스키마 검증은 그대로 쓴다.

추출 결과는 dict 형태(LLM 이 내놓는 JSON 과 같은 모양)로 돌려주고, store.build_graph 가 pydantic 으로 검증한다.
"""
from __future__ import annotations

import re

COMPANY_RE = re.compile(r"가맹본부는 ([가-힣\w(주)]+?)이다")
CLOSE_RE = re.compile(r"폐점률은 ([\d.]+)%이다")
STORES_RE = re.compile(r"가맹점 수는 (\d+)곳이다")
AVG_SALES_RE = re.compile(r"월평균 매출은 ([\d,]+)만 원이다")
FEE_RE = re.compile(r"가맹비는 ([\d,]+)만 원")
ROYALTY_RE = re.compile(r"로열티는 매출의 ([\d.]+)%이다")


def extract(chunk) -> dict:
    """청크 하나에서 {nodes, edges} 를 뽑는다. chunk 는 lake.Chunk."""
    nodes, edges = [], []
    ev = chunk.chunk_id
    body = chunk.text

    def node(label, key, **props):
        nodes.append({"label": label, "key": key, "props": props})
        return f"{label}:{key}"

    def edge(t, s, d):
        edges.append({"type": t, "src": s, "dst": d, "evidence": ev})

    if chunk.doc_id == "SHP-MASTER":  # 점포 대장 한 행: 점포 → 상권, 점포 → 컨셉
        cells = dict(p.split(": ", 1) for p in body.split(" / ") if ": " in p)
        if "매물ID" in cells:
            s = node("Shop", cells["매물ID"], id=cells["매물ID"], rent=int(cells["월세(만원)"]), deposit=int(cells["보증금(만원)"]),
                     keymoney=int(cells["권리금(만원)"]), pyeong=int(cells["평수"]), floor=int(cells["층"]))
            edge("IN_DISTRICT", s, node("District", cells["상권 코드"], id=cells["상권 코드"], name=cells["상권명"]))
            if cells.get("추천컨셉"):
                edge("FITS", s, node("Concept", cells["추천컨셉"], name=cells["추천컨셉"]))

    elif chunk.doc_id == "STAT-DIST" and chunk.heading.startswith("상권 통계"):  # 상권 속성
        cells = dict(p.split(": ", 1) for p in body.split(" / ") if ": " in p)
        if "상권 코드" in cells:
            node("District", cells["상권 코드"], id=cells["상권 코드"], name=cells["상권명"], type=cells["유형"],
                 weekday_flow=int(cells["평일 유동(명/일)"]), weekend_flow=int(cells["주말 유동(명/일)"]),
                 rent_per_pyeong=int(cells["평당 월세(만 원)"]), density=cells["밀도"], trend=cells["트렌드"],
                 cafe_count=int(cells["카페 수"]), vacancy=float(cells["공실률(%)"]))

    elif chunk.doc_id == "STAT-DIST" and chunk.heading.startswith("상권별 브랜드"):  # 상권 → 브랜드
        cells = dict(p.split(": ", 1) for p in body.split(" / ") if ": " in p)
        if "상권 코드" in cells and cells.get("브랜드"):
            d = node("District", cells["상권 코드"], id=cells["상권 코드"], name=cells["상권명"])
            b = node("Brand", cells["브랜드"], name=cells["브랜드"])
            # 점포 수는 상권마다 다르므로 브랜드 노드가 아니라 HAS_BRAND 관계의 속성이다
            edges.append({"type": "HAS_BRAND", "src": d, "dst": b, "evidence": ev, "props": {"stores_in": int(cells["점포 수"])}})

    elif chunk.doc_id.startswith("FRC-"):  # 정보공개서: 브랜드 → 가맹본부
        brand = chunk.heading.split()[0]
        if brand in ("모카빈", "카페온길", "브루잉스톤"):
            b = node("Brand", brand, name=brand)
            if (m := AVG_SALES_RE.search(body)):
                nodes[-1]["props"]["avg_sales"] = int(m.group(1).replace(",", ""))
            if (m := COMPANY_RE.search(body)):
                f = node("Franchisor", m.group(1), name=m.group(1))
                if (sm := STORES_RE.search(body)):
                    nodes[-1]["props"]["stores"] = int(sm.group(1))
                edge("OWNED_BY", b, f)
            if (m := CLOSE_RE.search(body)):
                # 폐점률은 가맹본부 속성 — 같은 문서에 회사명이 없으면 브랜드 속성으로라도 남긴다
                target = next((n for n in nodes if n["label"] == "Franchisor"), None) or nodes[-1]
                target["props"]["close_rate"] = float(m.group(1))
            if (m := FEE_RE.search(body)):
                nodes[-1]["props"]["franchise_fee"] = int(m.group(1).replace(",", ""))
            if (m := ROYALTY_RE.search(body)):
                nodes[-1]["props"]["royalty_pct"] = float(m.group(1))

    # 스키마 밖 항목 — LLM 추출에서 실제로 자주 생기는 실수를 일부러 섞어 검증 층을 시연한다
    if chunk.doc_id == "CONF-NOTES" and (m := re.search(r"(나도전|윤소희|고결) 고객", body)):
        for sid in re.findall(r"SH-\d{4}", body):
            edges.append({"type": "INTERESTED_IN", "src": f"Customer:{m.group(1)}", "dst": f"Shop:{sid}", "evidence": ev})
    if chunk.doc_id == "CONF-QA" and "재교육" in body:
        nodes.append({"label": "Team", "key": "컨설팅팀", "props": {}})
    return {"nodes": nodes, "edges": edges}
