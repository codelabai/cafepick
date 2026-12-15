"""외부 저장소(PostgreSQL·Redis·Neo4j)와 로컬 대체 모드의 상태를 한곳에서 보고한다."""
from __future__ import annotations

from .config import settings
from .db import backend_info as postgres_backend_info


def redis_status() -> dict:
    from .chat.service import CACHE, HISTORY
    errors = sorted({x for x in (CACHE.error, HISTORY.error) if x})
    backend = "redis" if "redis" in (CACHE.backend, HISTORY.backend) else "memory"
    return {"backend": backend, "redis": backend == "redis", "configured": bool(settings.redis_url),
            "cache": CACHE.backend, "history": HISTORY.backend, "error": "+".join(errors)}


def neo4j_status() -> dict:
    try:
        from .lake.runtime import lake
        return lake().graph.backend_info()
    except Exception as e:
        return {"backend": "memory", "neo4j": False, "configured": bool(settings.neo4j_uri),
                "database": settings.neo4j_database or "default", "namespace": settings.neo4j_namespace,
                "dataset": "", "error": type(e).__name__}


def persistence_status() -> dict:
    return postgres_backend_info() | {"redis": redis_status(), "neo4j": neo4j_status()}


def health_persistence() -> dict:
    """공개 /health 에는 호스트·계정을 내지 않고 모드만 보인다."""
    p = persistence_status()
    return {"backend": p["backend"], "postgres": p["postgres"],
            "redis": {"backend": p["redis"]["backend"]}, "neo4j": {"backend": p["neo4j"]["backend"]}}
