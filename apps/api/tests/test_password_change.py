"""Forgot-password and signed-in password change for employees and platform owners."""

from __future__ import annotations

import hashlib
import uuid
from types import SimpleNamespace

import fakeredis.aioredis
import pytest

from src.core.exceptions import ForbiddenError, UnauthorizedError, ValidationError
from src.core.redis import AuthVersionStore
from src.core.security import (
    create_access_token,
    create_platform_access_token,
    hash_password,
    verify_password,
)
from src.identity.service import (
    change_signed_in_password,
    request_password_reset,
    reset_password_with_token,
)


class _IdentitySession:
    def __init__(self, identity: SimpleNamespace) -> None:
        self.identity = identity
        self.added: list[object] = []

    async def execute(self, stmt: object, params: object | None = None) -> SimpleNamespace:
        _ = (stmt, params)
        return SimpleNamespace(
            scalar_one=lambda: self.identity,
            scalar_one_or_none=lambda: self.identity,
            all=lambda: [],
        )

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


def _identity(*, platform_admin: bool) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        email="owner@karyahr.test" if platform_admin else "employee@acmeindia.in",
        password_hash=hash_password("CurrentPass#2026"),
        status="active",
        mfa_enabled=platform_admin,
        mfa_secret_enc="enc" if platform_admin else None,
        deleted_at=None,
        is_platform_admin=platform_admin,
        must_change_password=False,
    )


def _store() -> AuthVersionStore:
    return AuthVersionStore(fakeredis.aioredis.FakeRedis())


@pytest.mark.asyncio
async def test_forgot_password_sends_code_for_platform_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = _identity(platform_admin=True)
    store = _store()
    delivered: list[str] = []

    async def _deliver(*, to_email: str, reset_code: str) -> bool:
        delivered.append(reset_code)
        assert to_email == identity.email
        return True

    monkeypatch.setattr("src.identity.service._deliver_password_reset_email", _deliver)
    result = await request_password_reset(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
    )
    assert result.message == (
        "If an active account exists for this email, a password reset code has been sent to that address."
    )
    assert result.debug_reset_token is None
    assert len(delivered) == 1
    stored = await store.get_password_reset_hash(identity.email)
    assert stored == hashlib.sha256(delivered[0].encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_forgot_password_keeps_generic_response_for_unknown_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivered: list[str] = []

    async def _deliver(*, to_email: str, reset_code: str) -> bool:
        delivered.append(reset_code)
        _ = to_email
        return True

    monkeypatch.setattr("src.identity.service._deliver_password_reset_email", _deliver)
    missing = SimpleNamespace()
    session = _IdentitySession(missing)  # type: ignore[arg-type]
    session.execute = _none_execute  # type: ignore[method-assign]
    result = await request_password_reset(
        session=session,  # type: ignore[arg-type]
        auth_store=_store(),
        email="nobody@example.test",
    )
    assert result.message == (
        "If an active account exists for this email, a password reset code has been sent to that address."
    )
    assert delivered == []


async def _none_execute(stmt: object, params: object | None = None) -> SimpleNamespace:
    _ = (stmt, params)
    return SimpleNamespace(
        scalar_one=lambda: None,
        scalar_one_or_none=lambda: None,
        all=lambda: [],
    )


@pytest.mark.asyncio
async def test_reset_password_accepts_platform_owner_code() -> None:
    identity = _identity(platform_admin=True)
    store = _store()
    raw = "platform-reset-code-1"
    await store.store_password_reset_hash(
        identity.email, hashlib.sha256(raw.encode("utf-8")).hexdigest(), ttl_seconds=900
    )
    outcome = await reset_password_with_token(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
        reset_token=raw,
        new_password="Replacement#2026",
    )
    assert outcome == {"status": "password_reset"}
    assert verify_password("Replacement#2026", identity.password_hash)
    assert await store.get_password_reset_hash(identity.email) is None
    assert await store.get_platform_auth_version(identity.id) == 2


@pytest.mark.asyncio
async def test_change_signed_in_password_keeps_platform_session() -> None:
    identity = _identity(platform_admin=True)
    store = _store()
    await store.set_platform_auth_version(identity.id, 1)
    token = create_platform_access_token(identity_id=identity.id, auth_version=1)
    result, refresh = await change_signed_in_password(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=store,
        access_token=token,
        current_password="CurrentPass#2026",
        new_password="Replacement#2026",
    )
    assert result.status == "authenticated"
    assert result.session_scope == "platform"
    assert result.access_token
    assert refresh
    assert verify_password("Replacement#2026", identity.password_hash)
    assert await store.get_platform_auth_version(identity.id) == 2


@pytest.mark.asyncio
async def test_change_signed_in_password_rejects_wrong_current_password() -> None:
    identity = _identity(platform_admin=True)
    store = _store()
    await store.set_platform_auth_version(identity.id, 1)
    token = create_platform_access_token(identity_id=identity.id, auth_version=1)
    with pytest.raises(ForbiddenError, match="Current password is incorrect"):
        await change_signed_in_password(
            session=_IdentitySession(identity),  # type: ignore[arg-type]
            auth_store=store,
            access_token=token,
            current_password="WrongPass#2026",
            new_password="Replacement#2026",
        )
    assert verify_password("CurrentPass#2026", identity.password_hash)


@pytest.mark.asyncio
async def test_change_signed_in_password_requires_session_and_policy() -> None:
    identity = _identity(platform_admin=False)
    store = _store()
    tenant_id = uuid.uuid4()
    membership_id = uuid.uuid4()
    await store.set_auth_version(tenant_id, identity.id, 1)
    token = create_access_token(
        identity_id=identity.id,
        tenant_id=tenant_id,
        membership_id=membership_id,
        auth_version=1,
        active_role="employee",
    )
    with pytest.raises(UnauthorizedError):
        await change_signed_in_password(
            session=_IdentitySession(identity),  # type: ignore[arg-type]
            auth_store=store,
            access_token="not-a-token",
            current_password="CurrentPass#2026",
            new_password="Replacement#2026",
        )
    with pytest.raises(ValidationError):
        await change_signed_in_password(
            session=_IdentitySession(identity),  # type: ignore[arg-type]
            auth_store=store,
            access_token=token,
            current_password="CurrentPass#2026",
            new_password="short",
        )
