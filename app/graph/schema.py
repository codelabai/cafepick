"""그래프 스키마: 허용 라벨·관계·방향을 코드로 못 박는다. (Day036 제약 스키마 기반 추출)

  (Shop)-[:IN_DISTRICT]->(District)         점포 → 상권
  (Shop)-[:FITS]->(Concept)                 점포에 맞는 창업 컨셉(중개 추천)
  (District)-[:HAS_BRAND]->(Brand)          상권에 입점한 프랜차이즈 브랜드
  (Brand)-[:OWNED_BY]->(Franchisor)         브랜드 → 가맹본부(폐점률은 Franchisor 속성)

고객·컨설턴트 같은 엔티티는 일부러 스키마에 넣지 않는다. 고객은 개인정보라 그래프에 남기지 않고,
권역 배정은 질문 유형에 필요하지 않다. 추출기가 이런 항목을 만들면 검증 층이 버리고 이유를 남긴다.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator

Label = Literal["Shop", "District", "Brand", "Franchisor", "Concept"]
RelType = Literal["IN_DISTRICT", "FITS", "HAS_BRAND", "OWNED_BY"]

ALLOWED = {
    ("IN_DISTRICT", "Shop", "District"),
    ("FITS", "Shop", "Concept"),
    ("HAS_BRAND", "District", "Brand"),
    ("OWNED_BY", "Brand", "Franchisor"),
}
KEY_PROP = {"Shop": "id", "District": "id", "Brand": "name", "Franchisor": "name", "Concept": "name"}
LABELS = {"Shop", "District", "Brand", "Franchisor", "Concept"}
REL_TYPES = {r for r, _, _ in ALLOWED}


class Node(BaseModel):
    label: Label
    key: str
    props: dict = {}

    @field_validator("key")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("빈 엔티티 이름")
        return v.strip()


class Edge(BaseModel):
    type: RelType
    src: str          # "Label:key"
    dst: str
    evidence: str     # 근거 청크 id — 벡터 인덱스와 같은 id (공유 ID, Day037)
    props: dict = {}  # 관계 속성 — 상권별 입점 수처럼 노드가 아니라 관계에 붙는 값

    def check_direction(self) -> None:
        s, d = self.src.split(":", 1)[0], self.dst.split(":", 1)[0]
        if (self.type, s, d) not in ALLOWED:
            raise ValueError(f"허용되지 않은 관계 방향: ({s})-[:{self.type}]->({d})")
