"""그래프 저장소(기본 인메모리, 선택 Neo4j). (Day019 그래프 모델, Day036~037)

항상 같은 모델(라벨·관계·속성)의 인메모리 스냅샷을 먼저 만든다. `CF_NEO4J_URI`/`NEO4J_URI`가 있으면
그 스냅샷을 Neo4j(AuraDB 등)에 MERGE로 동기화하고 읽기 전용 Cypher는 Neo4j에서 실행한다.
주소가 없거나 연결에 실패하면 인메모리 실행기로 자동 전환된다.

모든 관계는 근거 청크 id(evidence)를 가진다. 질의 결과에서 원문 청크로 바로 이동할 수 있고,
열람 등급 밖 청크가 근거인 관계는 보이지 않게 거른다(carpick: 역할 대신 Knowledge Lake 분류 등급).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import ValidationError

from ..domain import CLASS_RANK, find_brands, find_districts, find_shops
from .extract import extract
from .schema import Edge, Node


@dataclass
class KnowledgeGraph:
    nodes: dict[str, dict] = field(default_factory=dict)      # "Label:key" → {"label", "key", "props"}
    edges: list[Edge] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)         # 스키마 검증에서 버린 항목과 이유
    visible: dict[str, str] = field(default_factory=dict)      # chunk_id → 근거 청크 분류(public/internal/restricted)
    backend: str = "memory"                                    # memory | neo4j
    backend_error: str = ""                                    # 설정된 Neo4j 연결·동기화·질의 실패(타입명만)
    neo4j: object | None = None                                # 활성 Neo4jBackend. 없으면 인메모리 실행
    dataset: str = ""                                          # 그래프 내용 해시 — Neo4j 불변 스냅샷 키
    namespace: str = "cafepick"                                # 같은 Neo4j DB를 다른 프로젝트와 나누는 접두 속성

    # ---------------------------------------------------------------- 구성
    def add_node(self, raw: dict) -> None:
        n = Node(**raw)
        nid = f"{n.label}:{n.key}"
        cur = self.nodes.setdefault(nid, {"label": n.label, "key": n.key, "props": {}})
        cur["props"].update(n.props)

    def add_edge(self, raw: dict) -> None:
        e = Edge(**raw)
        e.check_direction()
        if not any(x.type == e.type and x.src == e.src and x.dst == e.dst and x.evidence == e.evidence for x in self.edges):
            self.edges.append(e)

    # ---------------------------------------------------------------- 권한
    def edge_visible(self, e: Edge, role: str | None) -> bool:
        """role = 열람 등급(max_class). None 이면 제한 없음(그래프 구축·운영 점검용)."""
        return role is None or CLASS_RANK[self.visible.get(e.evidence, "restricted")] <= CLASS_RANK[role]

    def edges_for(self, role: str | None) -> list[Edge]:
        return [e for e in self.edges if self.edge_visible(e, role)]

    # ---------------------------------------------------------------- 조회
    def find_entities_in(self, text: str) -> list[str]:
        ids = [f"Shop:{v}" for v in find_shops(text)] + [f"District:{d}" for d in find_districts(text)]
        ids += [f"Brand:{b}" for b in find_brands(text)]
        return [i for i in ids if i in self.nodes]

    def neighbors(self, nid: str, role: str | None = None) -> list[Edge]:
        return [e for e in self.edges_for(role) if nid in (e.src, e.dst)]

    def stats(self) -> dict:
        by_label: dict[str, int] = {}
        for n in self.nodes.values():
            by_label[n["label"]] = by_label.get(n["label"], 0) + 1
        by_rel: dict[str, int] = {}
        for e in self.edges:
            by_rel[e.type] = by_rel.get(e.type, 0) + 1
        return {"nodes": len(self.nodes), "edges": len(self.edges), "by_label": by_label, "by_rel": by_rel,
                "rejected": len(self.rejected), "backend": self.backend, "dataset": self.dataset}

    def backend_info(self) -> dict:
        """운영 화면용 그래프 저장소 상태. 비밀번호·연결 문자열은 넣지 않는다."""
        from ..config import settings
        active = self.neo4j is not None and self.backend == "neo4j"
        return {"backend": "neo4j" if active else "memory", "neo4j": active, "configured": bool(settings.neo4j_uri),
                "database": settings.neo4j_database or "default", "namespace": self.namespace, "dataset": self.dataset,
                "error": self.backend_error}

    # ---------------------------------------------------------------- 내보내기
    def to_cypher_script(self) -> str:
        """Neo4j 에 그대로 넣을 수 있는 MERGE 스크립트. 근거 청크 id 를 관계 속성으로 남긴다."""
        def lit(v):
            return str(v) if isinstance(v, (int, float)) else "'" + str(v).replace("'", "\\'") + "'"
        out = ["// cafepick 지식 그래프 — Neo4j Browser 에 붙여 넣어 실행 (교육용 가상 데이터)"]
        for nid, n in sorted(self.nodes.items()):
            props = {"key": n["key"], **n["props"]}
            out.append(f"MERGE (:{n['label']} {{{', '.join(f'{k}: {lit(v)}' for k, v in props.items())}}});")
        for e in self.edges:
            sl, sk = e.src.split(":", 1)
            dl, dk = e.dst.split(":", 1)
            eprops = {"evidence": e.evidence, **e.props}
            out.append(f"MATCH (a:{sl} {{key: {lit(sk)}}}), (b:{dl} {{key: {lit(dk)}}}) "
                       f"MERGE (a)-[:{e.type} {{{', '.join(f'{k}: {lit(v)}' for k, v in eprops.items())}}}]->(b);")
        return "\n".join(out) + "\n"

    def to_dot(self, focus: list[str] | None = None, role: str | None = None, hops: int = 2,
               highlight: set[str] | None = None) -> str:
        """화면용 Graphviz DOT. focus 가 있으면 그 주변 hops 단계만 그린다."""
        edges = self.edges_for(role)
        keep = set(focus or [])
        if focus:
            for _ in range(hops):
                keep |= {x for e in edges if e.src in keep or e.dst in keep for x in (e.src, e.dst)}
            edges = [e for e in edges if e.src in keep and e.dst in keep]
        nodes = {x for e in edges for x in (e.src, e.dst)} | keep
        style = {"Shop": ("#0b6b46", "box"), "District": ("#0b5cad", "ellipse"), "Concept": ("#7a4fd0", "ellipse"),
                 "Brand": ("#c2620a", "component"), "Franchisor": ("#d7262e", "octagon")}
        hl = highlight or set()
        lines = ['digraph G { rankdir=LR; bgcolor="transparent"; size="9,5.5"; ratio=compress; nodesep=0.25; ranksep=0.5; node [fontname="sans-serif", fontsize=11, style=filled, fontcolor=white]; edge [fontname="sans-serif", fontsize=9, color="#8a94a6", fontcolor="#5b6b7c"];']
        for nid in sorted(nodes):
            label = nid.split(":", 1)[0]
            color, shape = style.get(label, ("#888", "ellipse"))
            pen = ', penwidth=3, color="#ffc72c"' if nid in hl else ""
            lines.append(f'"{nid}" [label="{nid.split(":", 1)[1]}", fillcolor="{color}", shape={shape}{pen}];')
        seen = set()
        for e in edges:
            if (e.src, e.type, e.dst) in seen:
                continue
            seen.add((e.src, e.type, e.dst))
            bold = ', color="#ffc72c", penwidth=2.2' if e.src in hl and e.dst in hl else ""
            lines.append(f'"{e.src}" -> "{e.dst}" [label="{e.type}"{bold}];')
        return "\n".join(lines) + "\n}"


def build_graph(chunks) -> KnowledgeGraph:
    g = KnowledgeGraph()
    for c in chunks:
        g.visible[c.chunk_id] = c.cls
        raw = extract(c)
        for n in raw["nodes"]:
            try:
                g.add_node(n)
            except ValidationError as e:
                g.rejected.append({"item": n, "chunk": c.chunk_id, "reason": e.errors()[0]["msg"]})
        for e in raw["edges"]:
            try:
                g.add_edge(e)
            except (ValidationError, ValueError) as err:
                reason = err.errors()[0]["msg"] if isinstance(err, ValidationError) else str(err)
                g.rejected.append({"item": e, "chunk": c.chunk_id, "reason": reason})
    from .neo4j_backend import attach_neo4j
    return attach_neo4j(g)
