"""Security, MFA, Redis auth_version revocation, Tuple RBAC, and Support Access DB tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import fakeredis.aioredis
import pytest

from src.core.database import activate_tenant_rls
from src.core.exceptions import ForbiddenError, UnauthorizedError
from src.core.redis import AuthVersionStore
from src.core.security import (
    create_access_token,
    decode_token,
    decrypt_secret,
    encrypt_secret,
    generate_mfa_secret,
    get_totp_uri,
    hash_password,
    verify_password,
    verify_totp,
)
from src.identity.rbac import (
    DEFAULT_ROLE_TEMPLATES,
    DataScope,
    RoleGrantTuple,
    TargetResourceContext,
    assert_no_privilege_escalation,
    evaluate_tuple_permission,
)


def test_argon2_password_and_envelope_encryption() -> None:
    hashed = hash_password("StrongPass!2026")
    assert hashed.startswith("$argon2id$")
    assert verify_password("StrongPass!2026", hashed) is True
    assert verify_password("WrongPass!2026", hashed) is False

    secret = "PAN_ABCDE1234F"
    cipher = encrypt_secret(secret)
    assert cipher != secret
    assert decrypt_secret(cipher) == secret


def test_totp_mfa_roundtrip() -> None:
    import pyotp

    secret = generate_mfa_secret()
    uri = get_totp_uri(secret, "owner@acme.in")
    assert "otpauth://totp/" in uri
    assert "KaryaHR" in uri

    valid_code = pyotp.TOTP(secret).now()
    assert verify_totp(secret, valid_code) is True
    assert verify_totp(secret, "000000") is False


async def test_sub_second_auth_version_revocation_via_redis() -> None:
    fake_redis = fakeredis.aioredis.FakeRedis()
    store = AuthVersionStore(fake_redis)

    tenant_id = uuid.uuid4()
    identity_id = uuid.uuid4()
    membership_id = uuid.uuid4()

    await store.set_auth_version(tenant_id, identity_id, 1)
    token = create_access_token(
        identity_id=identity_id,
        tenant_id=tenant_id,
        membership_id=membership_id,
        auth_version=1,
    )
    decoded = decode_token(token, expected_type="access")
    assert decoded["av"] == 1

    # Role revoked -> auth_version incremented in Redis
    await store.set_auth_version(tenant_id, identity_id, 2)
    current_av = await store.get_auth_version(tenant_id, identity_id)
    assert current_av == 2
    assert current_av != decoded["av"]


async def test_password_reset_revokes_indexed_refresh_jtis() -> None:
    fake_redis = fakeredis.aioredis.FakeRedis()
    store = AuthVersionStore(fake_redis)
    identity_id = uuid.uuid4()
    membership_id = uuid.uuid4()
    jti = "refresh-jti-1"

    await store.store_refresh_jti(jti, membership_id, ttl_seconds=3600, identity_id=identity_id)
    assert await store.is_refresh_jti_active(jti) is True
    await store.revoke_all_refresh_jtis(identity_id)
    assert await store.is_refresh_jti_active(jti) is False


def test_tuple_rbac_prevents_multi_role_scope_leak() -> None:
    """User has HR Executive (Branch A) + Manager (DIRECT in Branch B).

    They MUST NOT gain HR Executive 'emp.edit' rights on their Branch B direct reportee!
    """
    actor_mid = uuid.uuid4()
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()
    reportee_mid = uuid.uuid4()

    hr_exec_tpl = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "hr_executive")
    mgr_tpl = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "reporting_manager")

    grants = [
        RoleGrantTuple(
            role_code="hr_executive",
            permissions=frozenset(hr_exec_tpl.permissions),
            sensitive_flags=frozenset(hr_exec_tpl.sensitive_flags),
            data_scope=DataScope.SCOPED,
            scope_branch_ids=frozenset({branch_a}),
        ),
        RoleGrantTuple(
            role_code="reporting_manager",
            permissions=frozenset(mgr_tpl.permissions),
            sensitive_flags=frozenset(mgr_tpl.sensitive_flags),
            data_scope=DataScope.DIRECT,
        ),
    ]

    branch_b_reportee = TargetResourceContext(
        target_membership_id=reportee_mid,
        target_branch_id=branch_b,
        is_direct_report=True,
    )

    # Allowed as Reporting Manager on Branch B direct reportee
    assert (
        evaluate_tuple_permission(
            grants,
            actor_membership_id=actor_mid,
            required_permission="attendance.approve",
            target=branch_b_reportee,
        )
        is True
    )

    # Denied HR Executive action on Branch B direct reportee (zero cross-role scope leak)
    assert (
        evaluate_tuple_permission(
            grants,
            actor_membership_id=actor_mid,
            required_permission="emp.edit",
            target=branch_b_reportee,
        )
        is False
    )

    # Allowed HR Executive action on Branch A employee
    branch_a_emp = TargetResourceContext(
        target_membership_id=uuid.uuid4(),
        target_branch_id=branch_a,
    )
    assert (
        evaluate_tuple_permission(
            grants,
            actor_membership_id=actor_mid,
            required_permission="emp.edit",
            target=branch_a_emp,
        )
        is True
    )


def test_department_head_is_department_scoped() -> None:
    templates = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    dept_tpl = templates["dept_head"]

    assert dept_tpl.default_scope == DataScope.DEPT
    assert dept_tpl.requires_mfa is True
    assert "emp.view" in dept_tpl.permissions
    assert "emp.edit" in dept_tpl.permissions
    assert "emp.create" not in dept_tpl.permissions
    assert "emp.delete" not in dept_tpl.permissions
    assert "roles.view" not in dept_tpl.permissions
    assert "roles.edit" not in dept_tpl.permissions
    assert "support_access.view" not in dept_tpl.permissions
    assert "billing.view" not in dept_tpl.permissions
    assert "payroll.run.view" not in dept_tpl.permissions
    assert "emp.compensation.view" not in dept_tpl.sensitive_flags
    assert templates["hr_head"].requires_mfa is True
    assert templates["hr_executive"].requires_mfa is True


def test_no_privilege_escalation_blocks_company_admin_from_payroll() -> None:
    admin_tpl = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "company_admin")
    owner_tpl = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "company_owner")

    assert "payroll.run.view" not in admin_tpl.permissions
    assert "emp.compensation.view" not in admin_tpl.permissions

    with pytest.raises(ForbiddenError):
        assert_no_privilege_escalation(
            actor_role_codes={"company_admin"},
            actor_permissions=set(admin_tpl.permissions),
            target_permissions={"emp.view", "payroll.run.view"},
        )

    # Company Owner is authorized to grant payroll/compensation permissions
    assert_no_privilege_escalation(
        actor_role_codes={"company_owner"},
        actor_permissions=set(owner_tpl.permissions),
        target_permissions={"emp.view", "payroll.run.view", "emp.compensation.view"},
    )


class _FakeResult:
    def __init__(self, row: object | None) -> None:
        self._row = row

    def scalar_one_or_none(self) -> object | None:
        return self._row


class _FakeAsyncSession:
    def __init__(self, grant_row: object | None) -> None:
        self.sql_statements: list[str] = []
        self._grant_row = grant_row

    async def execute(self, stmt: object, params: dict[str, object] | None = None) -> _FakeResult:
        self.sql_statements.append(str(stmt))
        if "support_access_grants" in str(stmt):
            return _FakeResult(self._grant_row)
        return _FakeResult(None)


async def test_support_access_db_guard_enforces_read_only_and_expiry() -> None:
    tid = uuid.uuid4()
    gid = uuid.uuid4()

    valid_readonly_grant = SimpleNamespace(
        id=gid,
        tenant_id=tid,
        access_level="read_only",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
        revoked_at=None,
    )
    session = _FakeAsyncSession(valid_readonly_grant)
    await activate_tenant_rls(session, tenant_id=tid, support_grant_id=gid)  # type: ignore[arg-type]

    assert any("set_config('app.current_tenant_id'" in s for s in session.sql_statements)
    assert any("SET TRANSACTION READ ONLY" in s for s in session.sql_statements)

    # Expired grant must raise 403 ForbiddenError
    expired_grant = SimpleNamespace(
        id=gid,
        tenant_id=tid,
        access_level="read_only",
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        revoked_at=None,
    )
    expired_session = _FakeAsyncSession(expired_grant)
    with pytest.raises(ForbiddenError):
        await activate_tenant_rls(
            expired_session,  # type: ignore[arg-type]
            tenant_id=tid,
            support_grant_id=gid,
        )

    # Revoked grant must raise 403 ForbiddenError
    revoked_grant = SimpleNamespace(
        id=gid,
        tenant_id=tid,
        access_level="edit",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
        revoked_at=datetime.now(UTC),
    )
    revoked_session = _FakeAsyncSession(revoked_grant)
    with pytest.raises(ForbiddenError):
        await activate_tenant_rls(
            revoked_session,  # type: ignore[arg-type]
            tenant_id=tid,
            support_grant_id=gid,
        )


def test_decode_token_rejects_wrong_type() -> None:
    token = create_access_token(
        identity_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        auth_version=1,
    )
    with pytest.raises(UnauthorizedError):
        decode_token(token, expected_type="refresh")
