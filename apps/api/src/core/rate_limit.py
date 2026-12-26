"""Shared Redis rate-limit helper for unauthenticated and public endpoints."""

from __future__ import annotations

from src.core.exceptions import RateLimitError
from src.core.redis import AuthVersionStore


async def enforce_rate_limit(
    auth_store: AuthVersionStore,
    *,
    scope: str,
    identifier: str,
    limit: int,
    ttl_seconds: int,
    message: str,
) -> None:
    current = await auth_store.get_failed_attempts(scope, identifier)
    if current >= limit:
        raise RateLimitError(message, retry_after_seconds=ttl_seconds)
    await auth_store.record_failed_attempt(scope, identifier, ttl_seconds=ttl_seconds)
