"""MFA enrollment can resume an unfinished setup and restarts on a new sign-in."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import fakeredis.aioredis
import pyotp
import pytest

from src.core.exceptions import UnauthorizedError
from src.core.redis import AuthVersionStore
from src.core.security import encrypt_secret, hash_password
from src.identity import service
from src.identity.schemas import WorkspaceSummary
from src.identity.service import (
    confirm_mfa_setup,
    login_with_password,
    setup_mfa_for_identity,
)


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


def _identity(*, mfa_enabled: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        email="owner@acmeindia.in",
        password_hash=hash_password("KaryaUAT#2026"),
        status="active",
        mfa_enabled=mfa_enabled,
        mfa_secret_enc=None,
        deleted_at=None,
        is_platform_admin=False,
        must_change_password=False,
    )


def _store() -> AuthVersionStore:
    return AuthVersionStore(fakeredis.aioredis.FakeRedis())


async def test_repeated_setup_returns_the_same_unfinished_secret() -> None:
    identity = _identity()
    session = _IdentitySession(identity)
    store = _store()

    first = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]
    second = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]

    assert first.secret == second.secret
    assert first.otpauth_uri == second.otpauth_uri
    assert await store.get_mfa_pending_secret(identity.id)


async def test_unfinished_setup_can_still_be_confirmed() -> None:
    identity = _identity()
    session = _IdentitySession(identity)
    store = _store()

    setup = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]
    resumed = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]
    await confirm_mfa_setup(session, identity.id, pyotp.TOTP(resumed.secret).now(), store)  # type: ignore[arg-type]

    assert identity.mfa_enabled is True
    assert identity.mfa_secret_enc
    assert await store.get_mfa_pending_secret(identity.id) is None
    assert setup.secret == resumed.secret


async def test_unreadable_pending_secret_starts_a_fresh_setup() -> None:
    identity = _identity()
    session = _IdentitySession(identity)
    store = _store()
    await store.store_mfa_pending_secret(identity.id, "not-a-valid-ciphertext", ttl_seconds=600)

    setup = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]

    assert setup.secret
    pending = await store.get_mfa_pending_secret(identity.id)
    assert pending is not None
    assert pending != "not-a-valid-ciphertext"


async def test_new_sign_in_restarts_mfa_enrollment(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = _identity()
    session = _IdentitySession(identity)
    store = _store()
    workspace = WorkspaceSummary(
        tenant_id=uuid.uuid4(),
        tenant_slug="acme-india",
        tenant_name="Acme India",
        membership_id=uuid.uuid4(),
        role_codes=["company_owner"],
        requires_mfa=True,
    )

    async def _workspaces(_session: object, _identity_id: uuid.UUID) -> list[WorkspaceSummary]:
        return [workspace]

    async def _not_locked(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(service, "_load_workspaces_for_identity", _workspaces)
    monkeypatch.setattr(service, "_requested_workspace_is_locked", _not_locked)
    monkeypatch.setattr(service, "_identity_has_locked_workspace", _not_locked)

    first_login, _ = await login_with_password(
        session=session,  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
        password="KaryaUAT#2026",
        tenant_slug="acme-india",
    )
    first_setup = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]
    resumed = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]

    second_login, _ = await login_with_password(
        session=session,  # type: ignore[arg-type]
        auth_store=store,
        email=identity.email,
        password="KaryaUAT#2026",
        tenant_slug="acme-india",
    )
    restarted = await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]

    assert first_login.status == "mfa_enrollment_required"
    assert second_login.status == "mfa_enrollment_required"
    assert first_setup.secret == resumed.secret
    assert restarted.secret != first_setup.secret
    with pytest.raises(UnauthorizedError):
        await confirm_mfa_setup(
            session,  # type: ignore[arg-type]
            identity.id,
            pyotp.TOTP(first_setup.secret).now(),
            store,
        )
    await confirm_mfa_setup(
        session,  # type: ignore[arg-type]
        identity.id,
        pyotp.TOTP(restarted.secret).now(),
        store,
    )
    assert identity.mfa_enabled is True


async def test_enabled_mfa_setup_still_requires_the_current_code() -> None:
    identity = _identity(mfa_enabled=True)
    identity.mfa_secret_enc = encrypt_secret(pyotp.random_base32())
    session = _IdentitySession(identity)
    store = _store()

    with pytest.raises(UnauthorizedError) as exc:
        await setup_mfa_for_identity(session, identity.id, store)  # type: ignore[arg-type]
    assert exc.value.code == "MFA_STEP_UP_REQUIRED"
