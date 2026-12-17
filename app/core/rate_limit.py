"""
Zero-dependency sliding-window rate limiter for FastAPI endpoints.

Protects authentication, search, AI analytics prompts, and document transfer routes
against brute-force and resource exhaustion while returning standard headers.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
import math
import threading
import time

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_service import record_audit_log
from app.core.config import settings


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._last_gc: float = 0.0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._last_gc = 0.0

    def check(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int, int]:
        """
        Record a request attempt and return `(allowed, remaining, retry_after_seconds)`.
        """
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            # Periodic GC of stale keys
            if now - self._last_gc > 300.0:
                stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
                for k in stale:
                    del self._buckets[k]
                self._last_gc = now

            q = self._buckets[key]
            while q and q[0] <= cutoff:
                q.popleft()

            if len(q) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - q[0])))
                return False, 0, retry_after

            q.append(now)
            remaining = max(0, limit - len(q))
            return True, remaining, 0


rate_limiter = SlidingWindowRateLimiter()


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(
    scope: str,
    limit: int | Callable[[], int],
    window_seconds: int = 60,
):
    """Build a FastAPI dependency that enforces a per-client sliding-window limit."""

    async def _dependency(request: Request, response: Response) -> None:
        if not settings.rate_limit_enabled:
            return
        max_req = limit() if callable(limit) else limit
        if max_req <= 0:
            return

        client = _client_key(request)
        key = f"{scope}:{client}"
        allowed, remaining, retry_after = rate_limiter.check(key, max_req, window_seconds)
        response.headers["X-RateLimit-Limit"] = str(max_req)
        response.headers["X-RateLimit-Remaining"] = str(remaining)

        if not allowed:
            # Best-effort audit log for rate limit violations without blocking error path
            try:
                from app.core.database import AsyncSessionLocal
                async with AsyncSessionLocal() as db:  # type: AsyncSession
                    record_audit_log(
                        db,
                        actor_id=None,
                        resource_type="security",
                        resource_id=None,
                        action="rate_limit_exceeded",
                        outcome="failure",
                        detail=f"Rate limit exceeded on scope '{scope}' ({max_req}/{window_seconds}s) from {client}.",
                        request=request,
                    )
                    await db.commit()
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many requests. Try again in {retry_after} seconds.",
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(max_req),
                    "X-RateLimit-Remaining": "0",
                },
            )

    return _dependency
