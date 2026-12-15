"""대화 상태와 시맨틱 답변 캐시. (Day015 Redis 대화 상태, Day090 시맨틱 캐시)

REDIS_URL(Upstash 의 rediss:// 주소 포함)이 있고 연결되면 Redis 를 쓰고, 없거나 연결할 수 없으면
같은 인터페이스의 메모리 구현으로 돌아간다. 대화·캐시는 다시 만들 수 있는 파생 상태이므로 서비스를 멈추지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

from ..config import settings
from ..lake.embedding import HashEmbedder, cosine

MAX_TURNS = 10
MAX_CACHE_ITEMS = 50
EMB = HashEmbedder("synonym")


def user_key(user: str) -> str:
    """외부 캐시 키에 로그인 아이디를 그대로 남기지 않는다(계정 추적·열거 완화)."""
    return hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]


def connect_redis(url: str):
    """짧은 연결 제한으로 Redis 클라이언트를 만든다. 실패해도 예외를 밖으로 던지지 않는다."""
    if not url:
        return None, ""
    try:
        import redis
        client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        client.ping()
        return client, ""
    except Exception as e:
        return None, type(e).__name__


class RedisBacked:
    prefix = "cafepick"

    def __init__(self, redis_url: str | None = None, client=None):
        self.configured_url = settings.redis_url if redis_url is None else redis_url
        self._r = client
        self.error = ""
        if self._r is None and self.configured_url:
            self._r, self.error = connect_redis(self.configured_url)
        self._lock = threading.Lock()

    @property
    def backend(self) -> str:
        return "redis" if self._r else "memory"

    @property
    def configured(self) -> bool:
        return bool(self.configured_url or self._r)

    def _disable_redis(self, e: Exception) -> None:
        self.error = type(e).__name__
        self._r = None

    def status(self) -> dict:
        return {"backend": self.backend, "configured": self.configured, "error": self.error}


class ConversationStore(RedisBacked):
    """사용자별 최근 대화. 마지막 대화 후 session_ttl 초가 지나면 사라진다."""

    def __init__(self, redis_url: str | None = None, ttl: int | None = None, clock=time.time, client=None):
        super().__init__(redis_url, client)
        self.ttl = ttl or settings.session_ttl_sec
        self.clock = clock
        self._mem: dict[str, list[dict]] = {}
        self.items = self._mem                 # 기존 테스트·평가의 items.clear() 호출과 호환

    def _key(self, user: str) -> str:
        return f"cafepick:hist:{user_key(user)}"

    def add(self, user: str, turn: dict) -> None:
        turn = {**turn, "ts": self.clock()}
        if self._r:
            try:
                key = self._key(user)
                self._r.rpush(key, json.dumps(turn, ensure_ascii=False))
                self._r.ltrim(key, -MAX_TURNS, -1)
                self._r.expire(key, self.ttl)
                return
            except Exception as e:
                self._disable_redis(e)
        with self._lock:
            rows = [t for t in self._mem.get(user, []) if self.clock() - t["ts"] < self.ttl]
            self._mem[user] = (rows + [turn])[-MAX_TURNS:]

    def get(self, user: str, default=None) -> list[dict]:
        if self._r:
            try:
                return [json.loads(x) for x in self._r.lrange(self._key(user), 0, -1)]
            except Exception as e:
                self._disable_redis(e)
        rows = self._mem.get(user, [])
        if rows and self.clock() - rows[-1]["ts"] >= self.ttl:
            self._mem.pop(user, None)
            return list(default or [])
        return list(rows) if rows else list(default or [])

    def clear(self, user: str | None = None) -> None:
        if self._r:
            try:
                keys = [self._key(user)] if user else list(self._r.scan_iter("cafepick:hist:*"))
                for key in keys:
                    self._r.delete(key)
            except Exception as e:
                self._disable_redis(e)
        with self._lock:
            if user:
                self._mem.pop(user, None)
            else:
                self._mem.clear()

    def all_activity(self) -> list[dict]:
        if self._r:
            data = {k.rsplit(":", 1)[-1]: [json.loads(x) for x in self._r.lrange(k, 0, -1)]
                    for k in self._r.scan_iter("cafepick:hist:*")}
        else:
            data = self._mem
        return [{"user": u, "turns": len(ts), "last_active": max(t["ts"] for t in ts)}
                for u, ts in sorted(data.items()) if ts]


class SemanticCache(RedisBacked):
    """질문 벡터가 거의 같으면(코사인 ≥ 0.96) 앞 답을 재사용한다. 고객별로 나눠 개인화 답이 섞이지 않게 한다."""

    def __init__(self, threshold: float = 0.96, ttl: int | None = None, redis_url: str | None = None, clock=time.time, client=None):
        super().__init__(redis_url, client)
        self.threshold, self.ttl, self.clock = threshold, ttl or settings.cache_ttl_sec, clock
        self.items: dict[str, list[dict]] = {}
        self.hits = self.misses = 0

    def _key(self, user: str) -> str:
        return f"cafepick:sem:{user_key(user)}"

    def _redis_items(self, user: str) -> list[dict]:
        return [json.loads(x) for x in self._r.lrange(self._key(user), 0, -1)]

    def get(self, user: str, q: str) -> dict | None:
        v = EMB.embed(q)
        now = self.clock()
        try:
            items = self._redis_items(user) if self._r else self.items.get(user, [])
        except Exception as e:
            self._disable_redis(e)
            items = self.items.get(user, [])
        for item in items:
            if now - item["ts"] < self.ttl and cosine(v, item["vector"]) >= self.threshold:
                self.hits += 1
                return item["answer"]
        self.misses += 1
        return None

    def put(self, user: str, q: str, ans: dict) -> None:
        item = {"vector": EMB.embed(q), "answer": ans, "ts": self.clock()}
        if self._r:
            try:
                key = self._key(user)
                self._r.rpush(key, json.dumps(item, ensure_ascii=False))
                self._r.ltrim(key, -MAX_CACHE_ITEMS, -1)
                self._r.expire(key, self.ttl)
                return
            except Exception as e:
                self._disable_redis(e)
        with self._lock:
            self.items.setdefault(user, []).append(item)
            self.items[user] = self.items[user][-MAX_CACHE_ITEMS:]

    def clear(self, user: str | None = None) -> None:
        if self._r:
            try:
                keys = [self._key(user)] if user else list(self._r.scan_iter("cafepick:sem:*"))
                for key in keys:
                    self._r.delete(key)
            except Exception as e:
                self._disable_redis(e)
        with self._lock:
            if user:
                self.items.pop(user, None)
            else:
                self.items.clear()

    def stats(self) -> dict:
        n = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses, "hit_rate": round(self.hits / n, 3) if n else 0.0} | self.status()
