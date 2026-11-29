"""Rate limits that survive multiple workers: Redis when REDIS_URL is set, in-process otherwise."""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque

log = logging.getLogger("kestrel.ratelimit")


class Memory:
    kind = "memory"

    def __init__(self):
        self._hits: dict = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False, int(window - (now - q[0])) + 1
            q.append(now)
            return True, 0


class Redis:
    """Sliding-window-ish: fixed windows of `window` seconds keyed by the window number (atomic INCR + EXPIRE)."""
    kind = "redis"

    def __init__(self, client):
        self.r = client

    def hit(self, key: str, limit: int, window: int) -> tuple[bool, int]:
        now = int(time.time())
        slot = now // window
        k = f"kestrel:rl:{key}:{slot}"
        try:
            pipe = self.r.pipeline()
            pipe.incr(k)
            pipe.expire(k, window + 5)
            count = pipe.execute()[0]
        except Exception as e:  # noqa: BLE001 - fail open rather than take the gateway down with Redis
            log.warning("redis rate limit unavailable, allowing: %s", e)
            return True, 0
        if int(count) > limit:
            return False, window - (now % window) + 1
        return True, 0


def make():
    url = os.environ.get("REDIS_URL", "").strip()
    if url:
        try:
            import redis
            client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
            client.ping()
            log.info("rate limits use Redis")
            return Redis(client)
        except Exception as e:  # noqa: BLE001
            log.warning("REDIS_URL set but Redis is unreachable (%s); using in-process limits", e)
    return Memory()


backend = make()
