"""Temporary passwords must be changed before MFA or a session is issued."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import fakeredis.aioredis
import pytest

from src.core.exceptions import ForbiddenError, UnauthorizedError, ValidationError
from src.core.redis import AuthVersionStore
from src.core.security import hash_password, verify_password
from src.identity.service import change_temporary_password, login_with_password


class _IdentitySession:
    def __init__(self, identity: SimpleNamespace) -> None:
        self.identity = identity

    async def execute(self, stmt: object, params: object | None = None) -> SimpleNamespace:
        _ = (stmt, params)
        return SimpleNamespace(
            scalar_one=lambda: self.identity,
            scalar_one_or_none=lambda: self.identity,
            all=lambda: [],
        )

    def add(self, _obj: object) -> None:
        return None

    async def flush(self) -> None:
        return None


def _identity(*, must_change_password: bool) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        email="sumit.chowdhary@spekkatech.com",
        password_hash=hash_password("TempPass#2026"),
        status="active",
        mfa_enabled=False,
        mfa_secret_enc=None,
        deleted_at=None,
        is_platform_admin=True,
        must_change_password=must_change_password,
    )


def _store() -> AuthVersionStore:
    return AuthVersionStore(fakeredis.aioredis.FakeRedis())


@pytest.mark.asyncio
async def test_login_stops_for_required_password_change() -> None:
    identity = _identity(must_change_password=True)
    result, refresh = await login_with_password(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=_store(),
        email=identity.email,
        password="TempPass#2026",
        tenant_slug=None,
    )
    assert result.status == "password_change_required"
    assert result.access_token is None
    assert result.mfa_challenge_token is None
    assert result.is_platform_admin is True
    assert refresh is None
    assert identity.must_change_password is True


@pytest.mark.asyncio
async def test_change_temporary_password_clears_flag() -> None:
    identity = _identity(must_change_password=True)
    store = _store()
    outcome = await change_temporary_password(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
        current_password="TempPass#2026",
        new_password="Permanent#2026",
    )
    assert outcome == {"status": "password_changed"}
    assert identity.must_change_password is False
    assert verify_password("Permanent#2026", identity.password_hash)

    result, _ = await login_with_password(
        session=_IdentitySession(identity),  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
        password="Permanent#2026",
        tenant_slug=None,
    )
    assert result.status == "mfa_enrollment_required"
    assert result.is_platform_admin is True
    assert result.mfa_challenge_token


@pytest.mark.asyncio
async def test_change_temporary_password_rejects_reuse_and_unflagged_accounts() -> None:
    flagged = _identity(must_change_password=True)
    with pytest.raises(ValidationError):
        await change_temporary_password(
            session=_IdentitySession(flagged),  # type: ignore[arg-type]
            auth_store=_store(),
            email=flagged.email,
            current_password="TempPass#2026",
            new_password="TempPass#2026",
        )

    unflagged = _identity(must_change_password=False)
    with pytest.raises(ForbiddenError):
        await change_temporary_password(
            session=_IdentitySession(unflagged),  # type: ignore[arg-type]
            auth_store=_store(),
            email=unflagged.email,
            current_password="TempPass#2026",
            new_password="Permanent#2026",
        )

    with pytest.raises(UnauthorizedError):
        await change_temporary_password(
            session=_IdentitySession(flagged),  # type: ignore[arg-type]
            auth_store=_store(),
            email=flagged.email,
            current_password="wrong-password",
            new_password="Permanent#2026",
        )
