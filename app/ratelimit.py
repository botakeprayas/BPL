"""Small in-memory rate limiting for the public (no login) endpoints. One process only."""
from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from app.config import get_settings


class RateLimiter:
    """Sliding window: at most `limit` hits per `window` seconds for each key."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()
        self._calls = 0

    def allow(self, key: str, limit: int, window: float = 60.0, now: float | None = None) -> tuple[bool, int]:
        """Returns (allowed, seconds_until_a_slot_frees_up)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False, max(1, int(q[0] + window - now) + 1)
            q.append(now)
            self._calls += 1
            if self._calls % 500 == 0:  # forget visitors who went away
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - window]:
                    del self._hits[k]
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class ConnectionCap:
    """Limits how many WebSocket connections one IP can hold open."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str, limit: int) -> bool:
        with self._lock:
            if self._counts.get(key, 0) >= limit:
                return False
            self._counts[key] = self._counts.get(key, 0) + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            n = self._counts.get(key, 0) - 1
            if n > 0:
                self._counts[key] = n
            else:
                self._counts.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()


public_limiter = RateLimiter()
ws_cap = ConnectionCap()
export_limiter = RateLimiter()  # PDF / image downloads: stricter, they cost more to produce


def client_ip(conn: HTTPConnection) -> str:
    if get_settings().trust_proxy_headers:
        forwarded = conn.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return conn.client.host if conn.client else "unknown"


def public_rate_limit(conn: HTTPConnection) -> None:
    """FastAPI dependency for the public pages: answers 429 with Retry-After when an IP is too busy."""
    ok, retry = public_limiter.allow(client_ip(conn), get_settings().public_rate_limit_per_minute)
    if not ok:
        raise HTTPException(status_code=429, detail="Too many requests. Please slow down.",
                            headers={"Retry-After": str(retry)})
    
def export_rate_limit(conn: HTTPConnection) -> None:
    """PDF and image downloads have their own, lower limit."""
    ok, retry = export_limiter.allow(client_ip(conn), get_settings().export_rate_limit_per_minute)
    if not ok:
        raise HTTPException(status_code=429, detail="Too many downloads. Please wait a moment.",
                            headers={"Retry-After": str(retry)})