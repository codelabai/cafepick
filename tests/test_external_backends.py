"""선택형 외부 DB — Redis 대화/캐시, Neo4j 그래프 어댑터의 계약 테스트.

실제 Upstash·AuraDB 자격증명이 없어도 어댑터 계약은 가짜 클라이언트로 검증하고,
설정이 없는 기본 모드는 기존 메모리 구현과 동일하게 동작해야 한다.
"""
import json

import pytest

from app.chat.state import ConversationStore, SemanticCache, user_key
from app.config import settings
from app.graph.cypher import TEMPLATES, neo4j_rewrite, run
from app.graph.neo4j_backend import Neo4jBackend, graph_fingerprint
from app.graph.store import KnowledgeGraph


class FakeRedis:
    def __init__(self):
        self.lists = {}
        self.values = {}
        self.expiry = {}
        self.deleted = []

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)

    def ltrim(self, key, start, end):
        rows = self.lists.get(key, [])
        self.lists[key] = rows[start:] if end == -1 else rows[start:end + 1]

    def expire(self, key, ttl):
        self.expiry[key] = ttl

    def lrange(self, key, start, end):
        rows = self.lists.get(key, [])
        return rows[start:] if end == -1 else rows[start:end + 1]

    def delete(self, key):
        self.deleted.append(key)
        self.lists.pop(key, None)
        self.values.pop(key, None)

    def scan_iter(self, pattern):
        prefix = pattern.rstrip("*")
        return [k for k in set(self.lists) | set(self.values) if k.startswith(prefix)]


def test_conversation_store_memory_ttl_and_turn_limit():
    now = [1000.0]
    store = ConversationStore(redis_url="", ttl=30, clock=lambda: now[0])
    for i in range(12):
        store.add("dojeon", {"q": f"질문{i}"})
    assert len(store.get("dojeon")) == 10
    assert store.get("dojeon")[0]["q"] == "질문2"
    now[0] += 31
    assert store.get("dojeon") == []
    assert store.backend == "memory"


def test_conversation_store_redis_roundtrip():
    r = FakeRedis()
    store = ConversationStore(redis_url="rediss://example", ttl=30, client=r)
    store.add("dojeon", {"q": "모카빈 폐점률", "ids": ["SH-1001"]})
    key = f"cafepick:hist:{user_key('dojeon')}"
    assert "dojeon" not in key
    assert store.backend == "redis" and r.expiry[key] == 30
    assert json.loads(r.lists[key][0])["ids"] == ["SH-1001"]
    assert store.get("dojeon")[0]["q"] == "모카빈 폐점률"
    store.clear("dojeon")
    assert key in r.deleted and store.get("dojeon") == []


def test_semantic_cache_memory_and_redis_roundtrip():
    ans = {"kind": "answer", "lines": [{"text": "폐점률은 7.5%입니다.", "refs": ["FRC-모카빈#c0"]}]}
    mem = SemanticCache(redis_url="", ttl=30)
    q = "모카빈 폐점률 알려줘"
    assert mem.get("dojeon", q) is None
    mem.put("dojeon", q, ans)
    assert mem.get("dojeon", q)["kind"] == "answer"
    assert mem.stats()["backend"] == "memory"

    r = FakeRedis()
    red = SemanticCache(redis_url="rediss://example", ttl=30, client=r)
    red.put("dojeon", q, ans)
    assert red.backend == "redis" and red.get("dojeon", q)["lines"][0]["refs"] == ["FRC-모카빈#c0"]
    assert r.expiry[f"cafepick:sem:{user_key('dojeon')}"] == 30


class FakeNode(dict):
    def __init__(self, label, props):
        super().__init__(props)
        self.labels = {label}


class FakeNeo4j:
    def __init__(self, records=(), error: Exception | None = None):
        self.records = list(records)
        self.error = error
        self.queries = []

    def query(self, cypher, params):
        self.queries.append((cypher, params))
        if self.error:
            raise self.error
        return list(self.records)


def branded_graph() -> KnowledgeGraph:
    g = KnowledgeGraph()
    g.visible["FRC-모카빈#c0"] = "public"
    g.add_node({"label": "Brand", "key": "모카빈", "props": {"name": "모카빈"}})
    g.add_node({"label": "Franchisor", "key": "모카빈(주)", "props": {"name": "모카빈(주)", "close_rate": 7.5, "stores": 128}})
    g.add_edge({"type": "OWNED_BY", "src": "Brand:모카빈", "dst": "Franchisor:모카빈(주)", "evidence": "FRC-모카빈#c0"})
    return g


def test_neo4j_rewrite_adds_snapshot_and_permission_filters():
    g = branded_graph()
    g.namespace, g.dataset = "cafepick", "snapshot1"
    q, params, meta = neo4j_rewrite(g, TEMPLATES["brand_franchisor"], {"brand": "모카빈"}, "public")
    assert "cf_r1:OWNED_BY" in q
    assert "b.namespace = $__ns" in q and "b.dataset = $__ds" in q
    assert "cf_r1.evidence_class IN $__classes" in q
    assert "cf_r1 AS __rel_cf_r1" in q and "b AS __node_b" in q
    assert params["brand"] == "모카빈" and params["__ns"] == "cafepick" and params["__ds"] == "snapshot1"
    assert params["__classes"] == ["public"]
    assert meta["node_vars"] == ["b", "f"] and meta["rel_vars"] == ["cf_r1"]


def test_neo4j_run_maps_rows_evidence_and_paths():
    record = {
        "b.name": "모카빈", "f.name": "모카빈(주)", "f.close_rate": 7.5, "f.stores": 128,
        "__rel_cf_r1": {"evidence": "FRC-모카빈#c0"},
        "__node_b": FakeNode("Brand", {"key": "모카빈", "name": "모카빈"}),
        "__node_f": FakeNode("Franchisor", {"key": "모카빈(주)", "name": "모카빈(주)"}),
    }
    g = branded_graph()
    g.namespace, g.dataset = "cafepick", "snapshot1"
    g.neo4j = FakeNeo4j([record])
    res = run(g, TEMPLATES["brand_franchisor"], {"brand": "모카빈"}, "public")
    assert res.error is None
    assert res.rows == [{"b.name": "모카빈", "f.name": "모카빈(주)", "f.close_rate": 7.5, "f.stores": 128}]
    assert res.evidence == [["FRC-모카빈#c0"]]
    assert res.paths == [["Brand:모카빈", "Franchisor:모카빈(주)"]]
    assert "__rel_cf_r1" in g.neo4j.queries[0][0]


def test_neo4j_failure_falls_back_to_memory_graph():
    g = branded_graph()
    g.namespace, g.dataset = "cafepick", "snapshot1"
    g.neo4j = FakeNeo4j(error=ConnectionError("down"))
    res = run(g, TEMPLATES["brand_franchisor"], {"brand": "모카빈"}, "public")
    assert res.error is None and res.rows[0]["f.close_rate"] == 7.5
    assert "ConnectionError" in g.backend_error


class FakeSession:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, query, params=None):
        self.calls.append((query, params or {}))
        return []


class FakeDriver:
    def __init__(self):
        self.session_obj = FakeSession()
        self.session_kwargs = []
        self.closed = False

    def verify_connectivity(self):
        return None

    def session(self, **kwargs):
        self.session_kwargs.append(kwargs)
        return self.session_obj

    def close(self):
        self.closed = True


def test_neo4j_backend_sync_writes_namespaced_snapshot_without_delete():
    g = branded_graph()
    g.namespace, g.dataset = "cafepick", graph_fingerprint(g)
    driver = FakeDriver()
    backend = Neo4jBackend("neo4j+s://example.databases.neo4j.io", "neo4j", "secret", database="neo4j",
                           namespace="cafepick", driver=driver)
    assert backend.active
    out = backend.sync(g)
    assert out == {"nodes": 2, "edges": 1}
    queries = "\n".join(q for q, _ in driver.session_obj.calls)
    assert "UNWIND $rows AS row" in queries and "MERGE (n:Brand" in queries
    assert "MATCH (a:Brand" in queries and "MERGE (a)-[r:OWNED_BY" in queries
    assert "DELETE" not in queries and "DETACH" not in queries
    assert all("secret" not in q for q in queries)
    assert driver.session_kwargs[0] == {"database": "neo4j"}


def test_health_reports_three_backend_modes(client):
    body = client.get("/health").json()
    persistence = body["persistence"]
    expected_postgres = bool(settings.database_url)
    assert persistence["postgres"] is expected_postgres
    assert persistence["backend"] == ("postgres" if expected_postgres else "sqlite+jsonl")
    assert persistence["redis"]["backend"] == "memory"
    assert persistence["neo4j"]["backend"] == "memory"
