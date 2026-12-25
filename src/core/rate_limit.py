import json
import logging
import math
import threading
import time
from collections.abc import Awaitable, Callable
from functools import lru_cache

from fastapi import Request

from core.config import get_settings
from core.exceptions import RateLimitError

logger = logging.getLogger("seekr.rate_limit")

_memory_lock = threading.Lock()
# Maps key -> (count, window_expires_at_epoch)
_memory_store: dict[str, tuple[int, float]] = {}


def reset_in_memory_limiter() -> None:
    """Clear all in-memory rate limit buckets (used in tests)."""
    with _memory_lock:
        _memory_store.clear()


def get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@lru_cache(maxsize=1)
def _get_redis_client(redis_url: str):
    import redis

    return redis.Redis.from_url(
        redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        decode_responses=True,
    )


def _check_memory_limit(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    with _memory_lock:
        current = _memory_store.get(key)
        if current is None or current[1] <= now:
            _memory_store[key] = (1, now + window_seconds)
            return True, window_seconds
        count, expires_at = current
        count += 1
        _memory_store[key] = (count, expires_at)
        retry_after = max(1, math.ceil(expires_at - now))
        return count <= limit, retry_after


def _check_redis_limit(
    redis_url: str, key: str, limit: int, window_seconds: int
) -> tuple[bool, int]:
    client = _get_redis_client(redis_url)
    pipe = client.pipeline(transaction=True)
    pipe.incr(key)
    pipe.ttl(key)
    count, ttl = pipe.execute()
    if count == 1 or ttl < 0:
        client.expire(key, window_seconds)
        ttl = window_seconds
    return int(count) <= limit, max(1, int(ttl))


def enforce_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return

    full_key = f"seekr:rl:{key}"
    if settings.environment != "test" and settings.redis_url.strip():
        try:
            allowed, retry_after = _check_redis_limit(
                settings.redis_url.strip(), full_key, limit, window_seconds
            )
        except Exception as exc:
            logger.warning(
                "Redis rate limiter unavailable (%s); failing open.",
                type(exc).__name__,
            )
            return
    else:
        allowed, retry_after = _check_memory_limit(full_key, limit, window_seconds)

    if not allowed:
        raise RateLimitError(
            "Too many requests. Please slow down and try again later.",
            retry_after=retry_after,
            details={"retry_after_seconds": retry_after},
        )


def rate_limit(
    scope: str,
    limit: int,
    window_seconds: int,
    *,
    by_ip: bool = True,
    by_email: bool = False,
    email_limit: int | None = None,
) -> Callable[[Request], Awaitable[None]]:
    """FastAPI dependency enforcing fixed-window rate limits by IP and/or JSON email."""

    async def _dependency(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return

        if by_ip:
            client_ip = get_client_ip(request)
            enforce_rate_limit(f"{scope}:ip:{client_ip}", limit, window_seconds)

        if by_email:
            email_value = await _extract_email_from_request(request)
            if email_value:
                enforce_rate_limit(
                    f"{scope}:email:{email_value}",
                    email_limit if email_limit is not None else limit,
                    window_seconds,
                )

    return _dependency


async def _extract_email_from_request(request: Request) -> str | None:
    try:
        raw_body = await request.body()
        if not raw_body:
            return None
        data = json.loads(raw_body)
        if isinstance(data, dict) and isinstance(data.get("email"), str):
            normalized = data["email"].strip().lower()
            return normalized or None
    except Exception:
        return None
    return None
