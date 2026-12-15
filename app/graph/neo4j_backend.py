"""Neo4j 지식 그래프 백엔드. (Day019 그래프 모델, Day036~037 GraphRAG)

`CF_NEO4J_URI`/`NEO4J_URI`가 없으면 기존 인메모리 그래프만 쓴다. 주소가 있으면 같은 스냅샷을
namespace + content-hash dataset 아래에 MERGE로 동기화하고, 읽기 전용 Cypher는 Neo4j에서 실행한다.
스냅샷은 불변 파생 데이터이므로 기존 데이터를 DELETE 하지 않는다. 연결·동기화·질의 실패 시에는
메모리 그래프로 돌아가 서비스가 멈추지 않게 하고, 실패 사실은 backend_error/운영 콘솔에 남긴다.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from urllib.parse import urlsplit

from ..config import settings


def graph_fingerprint(graph) -> str:
    """그래프 내용의 결정적 해시. 데이터가 바뀌면 새 dataset 스냅샷이 된다."""
    nodes = sorted((nid, json.dumps(n["props"], ensure_ascii=False, sort_keys=True, default=str))
                   for nid, n in graph.nodes.items())
    edges = sorted((e.type, e.src, e.dst, e.evidence, json.dumps(e.props, ensure_ascii=False, sort_keys=True, default=str))
                   for e in graph.edges)
    blob = json.dumps({"nodes": nodes, "edges": edges, "visible": sorted(graph.visible.items())},
                      ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


class Neo4jBackend:
    """작은 동기식 Neo4j 어댑터. driver를 주입하면 실제 서버 없이 계약을 테스트할 수 있다."""

    def __init__(self, uri: str = "", user: str = "neo4j", password: str = "", database: str = "",
                 namespace: str = "cafepick", driver=None):
        self.uri, self.database, self.namespace = uri, database, namespace
        self.driver = driver
        self.error = ""
        if self.driver is None and uri:
            try:
                from neo4j import GraphDatabase
                self.driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=3,
                                                   max_connection_lifetime=60)
                self.driver.verify_connectivity()
            except Exception as e:
                self.error = type(e).__name__
                self.driver = None

    @property
    def active(self) -> bool:
        return self.driver is not None

    @classmethod
    def from_settings(cls):
        return cls(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password,
                   settings.neo4j_database, settings.neo4j_namespace)

    def _session(self):
        kwargs = {"database": self.database} if self.database else {}
        return self.driver.session(**kwargs)

    def sync(self, graph) -> dict:
        """현재 dataset 스냅샷을 MERGE로 적재한다. 지우지 않으므로 이전 스냅샷도 안전하게 남는다."""
        if not self.active:
            return {"nodes": 0, "edges": 0}
        ns, ds = graph.namespace, graph.dataset
        by_label = defaultdict(list)
        for n in graph.nodes.values():
            props = {"namespace": ns, "dataset": ds, "key": n["key"], **n["props"]}
            by_label[n["label"]].append({"key": n["key"], "props": props})
        by_shape = defaultdict(list)
        for e in graph.edges:
            sl, sk = e.src.split(":", 1)
            dl, dk = e.dst.split(":", 1)
            props = {**e.props, "namespace": ns, "dataset": ds, "evidence": e.evidence,
                     "evidence_class": graph.visible.get(e.evidence, "restricted")}
            by_shape[(e.type, sl, dl)].append({"src_key": sk, "dst_key": dk, "evidence": e.evidence, "props": props})
        with self._session() as session:
            for label, rows in sorted(by_label.items()):
                session.run(f"UNWIND $rows AS row "
                            f"MERGE (n:{label} {{namespace: $ns, dataset: $ds, key: row.key}}) "
                            f"SET n += row.props",
                            {"rows": rows, "ns": ns, "ds": ds})
            for (typ, sl, dl), rows in sorted(by_shape.items()):
                session.run(f"UNWIND $rows AS row "
                            f"MATCH (a:{sl} {{namespace: $ns, dataset: $ds, key: row.src_key}}), "
                            f"(b:{dl} {{namespace: $ns, dataset: $ds, key: row.dst_key}}) "
                            f"MERGE (a)-[r:{typ} {{namespace: $ns, dataset: $ds, evidence: row.evidence}}]->(b) "
                            f"SET r += row.props",
                            {"rows": rows, "ns": ns, "ds": ds})
        return {"nodes": len(graph.nodes), "edges": len(graph.edges)}

    def query(self, cypher: str, params: dict) -> list:
        with self._session() as session:
            return list(session.run(cypher, params))

    def close(self) -> None:
        if self.driver:
            self.driver.close()

    def info(self, graph=None) -> dict:
        host = urlsplit(self.uri).hostname if self.uri else ""
        out = {"backend": "neo4j" if self.active else "memory", "neo4j": self.active, "configured": bool(self.uri),
               "host": host, "database": self.database or "default", "namespace": self.namespace, "error": self.error}
        if graph is not None:
            out["dataset"] = graph.dataset
        return out


def attach_neo4j(graph):
    """인메모리 그래프를 만든 뒤, 설정이 있으면 Neo4j 스냅샷으로 연결한다."""
    graph.dataset = graph_fingerprint(graph)
    graph.namespace = settings.neo4j_namespace
    if not settings.neo4j_uri:
        return graph
    backend = Neo4jBackend.from_settings()
    if backend.active:
        try:
            backend.sync(graph)
        except Exception as e:
            backend.error = type(e).__name__
    if backend.active and not backend.error:
        graph.neo4j = backend
        graph.backend = "neo4j"
    else:
        graph.backend_error = backend.error or "connect_failed"
        try:
            backend.close()
        except Exception:
            pass
    return graph
