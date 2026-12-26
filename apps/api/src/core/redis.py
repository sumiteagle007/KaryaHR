"""Redis client and sub-second auth_version / refresh-token revocation store."""

from __future__ import annotations

import uuid
from typing import Any, Protocol

import redis.asyncio as aioredis

from src.core.config import settings


class AsyncRedisLike(Protocol):
    """Minimal async Redis protocol satisfied by redis.asyncio.Redis and fakeredis."""

    def get(self, name: str) -> Any: ...
    def set(self, name: str, value: str | int, ex: int | None = None) -> Any: ...
    def delete(self, *names: str) -> Any: ...
    def sadd(self, name: str, *values: str) -> Any: ...
    def smembers(self, name: str) -> Any: ...
    def expire(self, name: str, time: int) -> Any: ...
    def incr(self, name: str) -> Any: ...


class AuthVersionStore:
    """Manages sub-second JWT revocation via per-membership auth_version & refresh JTIs."""

    def __init__(self, client: AsyncRedisLike) -> None:
        self._client = client

    @staticmethod
    def _av_key(tenant_id: uuid.UUID, identity_id: uuid.UUID) -> str:
        return f"auth_ver:{tenant_id}:{identity_id}"

    @staticmethod
    def _platform_av_key(identity_id: uuid.UUID) -> str:
        return f"platform_auth_ver:{identity_id}"

    @staticmethod
    def _refresh_key(jti: str) -> str:
        return f"refresh_jti:{jti}"

    @staticmethod
    def _identity_refresh_key(identity_id: uuid.UUID) -> str:
        return f"refresh_ident:{identity_id}"

    @staticmethod
    def _rate_key(scope: str, identifier: str) -> str:
        return f"auth_rl:{scope}:{identifier}"

    @staticmethod
    def _pw_reset_key(email_norm: str) -> str:
        return f"pw_reset:{email_norm}"

    @staticmethod
    def _mfa_challenge_key(identity_id: uuid.UUID) -> str:
        return f"mfa_challenge:{identity_id}"

    @staticmethod
    def _mfa_pending_key(identity_id: uuid.UUID) -> str:
        return f"mfa_pending:{identity_id}"

    @staticmethod
    def _selfie_grant_key(tenant_id: uuid.UUID, s3_key: str) -> str:
        return f"selfie_grant:{tenant_id}:{s3_key}"

    @staticmethod
    def _refresh_reuse_key(jti: str) -> str:
        return f"refresh_reuse:{jti}"

    @staticmethod
    def _totp_step_key(identity_id: uuid.UUID) -> str:
        return f"totp_step:{identity_id}"

    @staticmethod
    def _sso_state_key(state: str) -> str:
        return f"sso_state:{state}"

    @staticmethod
    def _access_deny_key(jti: str) -> str:
        return f"access_deny:{jti}"

    async def set_auth_version(
        self, tenant_id: uuid.UUID, identity_id: uuid.UUID, auth_version: int
    ) -> None:
        await self._client.set(self._av_key(tenant_id, identity_id), str(auth_version))

    async def get_auth_version(
        self, tenant_id: uuid.UUID, identity_id: uuid.UUID
    ) -> int | None:
        raw = await self._client.get(self._av_key(tenant_id, identity_id))
        if raw is None:
            return None
        return int(raw.decode("utf-8") if isinstance(raw, bytes) else raw)

    async def set_platform_auth_version(self, identity_id: uuid.UUID, auth_version: int) -> None:
        await self._client.set(self._platform_av_key(identity_id), str(auth_version))

    async def get_platform_auth_version(self, identity_id: uuid.UUID) -> int | None:
        raw = await self._client.get(self._platform_av_key(identity_id))
        if raw is None:
            return None
        return int(raw.decode("utf-8") if isinstance(raw, bytes) else raw)

    async def store_refresh_jti(
        self,
        jti: str,
        membership_id: uuid.UUID,
        ttl_seconds: int,
        identity_id: uuid.UUID | None = None,
    ) -> None:
        await self._client.set(self._refresh_key(jti), str(membership_id), ex=ttl_seconds)
        if identity_id is not None:
            ident_key = self._identity_refresh_key(identity_id)
            await self._client.sadd(ident_key, jti)
            await self._client.expire(ident_key, ttl_seconds)

    async def is_refresh_jti_active(self, jti: str) -> bool:
        return await self._client.get(self._refresh_key(jti)) is not None

    async def revoke_refresh_jti(self, jti: str, *, identity_id: uuid.UUID | None = None) -> None:
        await self._client.delete(self._refresh_key(jti))
        if identity_id is not None:
            await self._client.set(self._refresh_reuse_key(jti), str(identity_id), ex=7 * 86400)

    async def reused_refresh_identity(self, jti: str) -> uuid.UUID | None:
        raw = await self._client.get(self._refresh_reuse_key(jti))
        if raw is None:
            return None
        value = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        return uuid.UUID(value)

    async def remember_totp_step(self, identity_id: uuid.UUID, timestep: int) -> bool:
        """Return False when this timestep was already accepted (replay)."""
        key = self._totp_step_key(identity_id)
        raw = await self._client.get(key)
        if raw is not None:
            last = int(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            if timestep <= last:
                return False
        await self._client.set(key, str(timestep), ex=120)
        return True

    async def store_sso_state(self, state: str, payload: str, *, ttl_seconds: int = 600) -> None:
        await self._client.set(self._sso_state_key(state), payload, ex=ttl_seconds)

    async def pop_sso_state(self, state: str) -> str | None:
        raw = await self._client.get(self._sso_state_key(state))
        if raw is None:
            return None
        await self._client.delete(self._sso_state_key(state))
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def deny_access_jti(self, jti: str, *, ttl_seconds: int) -> None:
        await self._client.set(self._access_deny_key(jti), "1", ex=max(1, ttl_seconds))

    async def is_access_jti_denied(self, jti: str) -> bool:
        return await self._client.get(self._access_deny_key(jti)) is not None

    async def revoke_all_refresh_jtis(self, identity_id: uuid.UUID) -> None:
        ident_key = self._identity_refresh_key(identity_id)
        raw_jtis = await self._client.smembers(ident_key)
        for raw in raw_jtis or []:
            jti = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            await self._client.delete(self._refresh_key(jti))
        await self._client.delete(ident_key)

    async def get_failed_attempts(self, scope: str, identifier: str) -> int:
        raw = await self._client.get(self._rate_key(scope, identifier))
        if raw is None:
            return 0
        return int(raw.decode("utf-8") if isinstance(raw, bytes) else raw)

    async def record_failed_attempt(
        self, scope: str, identifier: str, *, ttl_seconds: int = 300
    ) -> int:
        key = self._rate_key(scope, identifier)
        nxt = int(await self._client.incr(key))
        if nxt == 1:
            await self._client.expire(key, ttl_seconds)
        return nxt

    async def clear_failed_attempts(self, scope: str, identifier: str) -> None:
        await self._client.delete(self._rate_key(scope, identifier))

    async def store_password_reset_hash(
        self, email_norm: str, token_sha256: str, *, ttl_seconds: int = 900
    ) -> None:
        await self._client.set(self._pw_reset_key(email_norm), token_sha256, ex=ttl_seconds)

    async def get_password_reset_hash(self, email_norm: str) -> str | None:
        raw = await self._client.get(self._pw_reset_key(email_norm))
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def clear_password_reset_hash(self, email_norm: str) -> None:
        await self._client.delete(self._pw_reset_key(email_norm))

    async def store_mfa_challenge_jti(
        self, identity_id: uuid.UUID, jti: str, *, ttl_seconds: int = 300
    ) -> None:
        await self._client.set(self._mfa_challenge_key(identity_id), jti, ex=ttl_seconds)

    async def get_mfa_challenge_jti(self, identity_id: uuid.UUID) -> str | None:
        raw = await self._client.get(self._mfa_challenge_key(identity_id))
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def store_mfa_pending_secret(
        self, identity_id: uuid.UUID, secret_enc: str, *, ttl_seconds: int = 600
    ) -> None:
        await self._client.set(self._mfa_pending_key(identity_id), secret_enc, ex=ttl_seconds)

    async def get_mfa_pending_secret(self, identity_id: uuid.UUID) -> str | None:
        raw = await self._client.get(self._mfa_pending_key(identity_id))
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def clear_mfa_pending_secret(self, identity_id: uuid.UUID) -> None:
        await self._client.delete(self._mfa_pending_key(identity_id))

    async def clear_mfa_challenge_jti(self, identity_id: uuid.UUID) -> None:
        await self._client.delete(self._mfa_challenge_key(identity_id))

    async def store_selfie_grant(
        self,
        tenant_id: uuid.UUID,
        s3_key: str,
        payload: str,
        *,
        ttl_seconds: int = 300,
    ) -> None:
        await self._client.set(self._selfie_grant_key(tenant_id, s3_key), payload, ex=ttl_seconds)

    async def get_selfie_grant(self, tenant_id: uuid.UUID, s3_key: str) -> str | None:
        raw = await self._client.get(self._selfie_grant_key(tenant_id, s3_key))
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def clear_selfie_grant(self, tenant_id: uuid.UUID, s3_key: str) -> None:
        await self._client.delete(self._selfie_grant_key(tenant_id, s3_key))


_redis_client: aioredis.Redis | None = None


def get_redis_client() -> aioredis.Redis:
    """Return singleton async Redis client."""
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(settings.redis_url, decode_responses=False)
    return _redis_client


def get_auth_store() -> AuthVersionStore:
    """FastAPI dependency returning AuthVersionStore."""
    return AuthVersionStore(get_redis_client())
