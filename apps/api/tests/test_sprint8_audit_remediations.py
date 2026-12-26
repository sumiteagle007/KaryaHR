"""Sprint 8 Regression Tests: Independent Verification of BUG-101 through BUG-112 Remediations."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError as PydanticValidationError

from src.core.config import Settings
from src.core.exceptions import ConflictError, ForbiddenError
from src.employees.models import Employee
from src.exits.models import ExitRequest
from src.exits.service import _to_exit_response
from src.expenses.engine import resolve_open_reimbursement_period
from src.identity.dependencies import build_employee_target_context, compute_subordinate_ids
from src.identity.rbac import (
    DEFAULT_ROLE_TEMPLATES,
    DataScope,
    RoleGrantTuple,
    evaluate_tuple_permission,
    has_capability_grant,
)
from src.identity.schemas import AuthMeResponse
from src.onboarding.service import verify_pre_joiner_invite_token
from src.payroll.engine import deduplicate_employee_ids_preserving_order
from src.workflows.engine import resolve_workflow_step_progression


def test_bug101_prod_settings_rejects_default_dev_keys_and_terraform_aligns() -> None:
    # Default dev keys must fail closed in prod and staging
    for env_name in ("prod", "production", "staging"):
        with pytest.raises(PydanticValidationError):
            Settings(app_env=env_name)
        with pytest.raises(PydanticValidationError):
            Settings(
                app_env=env_name,
                jwt_secret_key="real-production-jwt-signing-secret-key-64bytes",
            )

    valid_prod = Settings(
        app_env="prod",
        jwt_secret_key="real-production-jwt-signing-secret-key-64bytes",
        envelope_encryption_key="real-production-fernet-envelope-key-material-64b",
        database_url="postgresql+asyncpg://karyahr_app:prod-app-secret@db:5432/karyahr?ssl=require",
        migration_database_url="postgresql+asyncpg://karyahr_migrator:prod-migrator-secret@db:5432/karyahr?ssl=require",
        redis_url="rediss://redis:6379/0",
        celery_broker_url="rediss://redis:6379/1",
    )
    assert valid_prod.app_env == "prod"

    repo_root = Path(__file__).resolve().parents[3]
    tf_main = (repo_root / "infra" / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert '"JWT_SECRET_KEY"' in tf_main
    assert '"ENVELOPE_ENCRYPTION_KEY"' in tf_main
    assert '"APP_SECRET_KEY"' not in tf_main


def test_bug102_exits_bola_closed_employee_uses_self_resign_only() -> None:
    tpl_map = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    assert "exit.create" not in tpl_map["employee"].permissions
    assert "exit.self.resign" in tpl_map["employee"].permissions
    for hr_role in ("company_owner", "hr_head", "hr_executive", "payroll_admin"):
        assert "exit.create" in tpl_map[hr_role].permissions


def test_bug103_capability_gate_allows_scoped_roles_and_recursive_subtree() -> None:
    tpl_map = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    emp_grant = RoleGrantTuple(
        role_code="employee",
        permissions=frozenset(tpl_map["employee"].permissions),
        sensitive_flags=frozenset(),
        data_scope=DataScope.SELF,
    )
    mgr_grant = RoleGrantTuple(
        role_code="reporting_manager",
        permissions=frozenset(tpl_map["reporting_manager"].permissions),
        sensitive_flags=frozenset(),
        data_scope=DataScope.SUB_TREE,
    )
    bhr_branch = uuid.uuid4()
    bhr_grant = RoleGrantTuple(
        role_code="hr_executive",
        permissions=frozenset(tpl_map["hr_executive"].permissions),
        sensitive_flags=frozenset(tpl_map["hr_executive"].sensitive_flags),
        data_scope=DataScope.SCOPED,
        scope_branch_ids=frozenset({bhr_branch}),
    )

    # Route capability gate passes for Manager & Branch HR
    assert has_capability_grant([emp_grant, mgr_grant], required_permission="expense.approve")
    assert has_capability_grant([emp_grant, bhr_grant], required_permission="emp.create")

    # Tuple atomicity preserved: split (perm without flag) + (flag without perm) must fail
    split_a = RoleGrantTuple(
        role_code="r1",
        permissions=frozenset({"payroll.run.view"}),
        sensitive_flags=frozenset(),
        data_scope=DataScope.TENANT_ALL,
    )
    split_b = RoleGrantTuple(
        role_code="r2",
        permissions=frozenset({"org.view"}),
        sensitive_flags=frozenset({"payroll.run.view"}),
        data_scope=DataScope.TENANT_ALL,
    )
    assert not has_capability_grant(
        [split_a, split_b],
        required_permission="payroll.run.view",
        required_sensitive_flag="payroll.run.view",
    )

    # Recursive multi-level reporting subtree (VP -> Manager -> Lead -> IC) + cycle safety
    vp, mgr, lead, ic, outsider = (uuid.uuid4() for _ in range(5))
    mgr_map: dict[uuid.UUID, uuid.UUID | None] = {
        vp: None,
        mgr: vp,
        lead: mgr,
        ic: lead,
        outsider: outsider,  # self-cycle edge case
    }
    direct_ids, subtree_ids = compute_subordinate_ids(mgr_map, vp)
    assert direct_ids == {mgr}
    assert subtree_ids == {mgr, lead, ic}

    actor_mid = uuid.uuid4()
    skip_target = build_employee_target_context(
        target_membership_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        target_branch_id=uuid.uuid4(),
        target_dept_id=uuid.uuid4(),
        target_emp_id=ic,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    assert evaluate_tuple_permission(
        [mgr_grant],
        actor_membership_id=actor_mid,
        required_permission="expense.approve",
        target=skip_target,
    )


def test_bug104_payroll_runs_require_sensitive_flag_and_fnf_redaction() -> None:
    tpl_map = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    hr_head_grant = RoleGrantTuple(
        role_code="hr_head",
        permissions=frozenset(tpl_map["hr_head"].permissions),
        sensitive_flags=frozenset(tpl_map["hr_head"].sensitive_flags),
        data_scope=DataScope.TENANT_ALL,
    )
    # HR Head lacks 'payroll.run.view' in sensitive_flags -> blocked from payroll financial runs
    assert not has_capability_grant(
        [hr_head_grant],
        required_permission="payroll.run.view",
        required_sensitive_flag="payroll.run.view",
    )

    now = datetime.now(UTC)
    tid = uuid.uuid4()
    emp = Employee(
        id=uuid.uuid4(),
        tenant_id=tid,
        legal_entity_id=uuid.uuid4(),
        branch_id=uuid.uuid4(),
        dept_id=uuid.uuid4(),
        designation_id=uuid.uuid4(),
        emp_code="EMP-0099",
        first_name="Vikram",
        last_name="Rao",
        work_email="vikram@acme.in",
        doj=date(2022, 4, 1),
    )
    ex = ExitRequest(
        id=uuid.uuid4(),
        tenant_id=tid,
        employee_id=emp.id,
        separation_type="resignation",
        initiated_by_role="employee",
        resignation_date=date(2026, 11, 1),
        notice_period_days=30,
        calculated_lwd=date(2026, 12, 1),
        approved_lwd=date(2026, 12, 1),
        notice_buyout_days=Decimal("0.00"),
        notice_shortfall_days=Decimal("0.00"),
        encashable_leave_days=Decimal("5.00"),
        status="fnf_computed",
        fnf_summary_jsonb={"net_settlement": "145000.00", "gross_pay": "160000.00"},
        created_at=now,
    )
    redacted = _to_exit_response(ex, emp, include_fnf_financials=False)
    unredacted = _to_exit_response(ex, emp, include_fnf_financials=True)
    assert redacted.fnf_summary == {}
    assert unredacted.fnf_summary["net_settlement"] == "145000.00"


def test_bug105_stage2_deduplicates_multi_segment_employee_ids() -> None:
    emp_1, emp_2 = uuid.uuid4(), uuid.uuid4()
    assert deduplicate_employee_ids_preserving_order([emp_1, emp_2, emp_1]) == [emp_1, emp_2]


def test_bug107_public_pre_joiner_invite_token_verification_and_expiry() -> None:
    raw = "secure-prejoiner-invite-token-value-12345"
    token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)

    # Valid active 14-day token succeeds
    verify_pre_joiner_invite_token(
        raw_token=raw,
        expected_token_hash=token_hash,
        token_expires_at=now + timedelta(days=14),
        status="invited",
        now=now,
    )

    # Wrong token blocked
    with pytest.raises(ForbiddenError) as exc_bad:
        verify_pre_joiner_invite_token(
            raw_token="wrong-token-value-00000000000",
            expected_token_hash=token_hash,
            token_expires_at=now + timedelta(days=14),
            status="invited",
            now=now,
        )
    assert exc_bad.value.code == "PRE_JOINER_TOKEN_INVALID"

    # Expired token blocked
    with pytest.raises(ForbiddenError) as exc_exp:
        verify_pre_joiner_invite_token(
            raw_token=raw,
            expected_token_hash=token_hash,
            token_expires_at=now - timedelta(minutes=1),
            status="invited",
            now=now,
        )
    assert exc_exp.value.code == "PRE_JOINER_TOKEN_EXPIRED"

    # Already converted blocked
    with pytest.raises(ConflictError) as exc_conv:
        verify_pre_joiner_invite_token(
            raw_token=raw,
            expected_token_hash=token_hash,
            token_expires_at=now + timedelta(days=5),
            status="converted",
            now=now,
        )
    assert exc_conv.value.code == "ALREADY_CONVERTED"


def test_bug108_multi_step_workflow_progression_and_post_cutoff_expense_roll_forward() -> None:
    steps = [
        {"approver_role": "reporting_manager", "sla_hours": 24},
        {"approver_role": "hr_head", "sla_hours": 36},
    ]
    delegation = {"ooo_delegates": {"hr_head": "company_owner"}}

    # Step 1 approve advances to Step 2 and applies OOO delegation
    st1, next_step, next_role, sla = resolve_workflow_step_progression(
        steps_jsonb=steps,
        delegation_rules_jsonb=delegation,
        current_step=1,
        decision="approve",
    )
    assert (st1, next_step, next_role, sla) == ("pending", 2, "company_owner", 36)

    # Step 2 approve completes workflow
    st2, final_step, final_role, _ = resolve_workflow_step_progression(
        steps_jsonb=steps,
        delegation_rules_jsonb=delegation,
        current_step=2,
        decision="approve",
    )
    assert (st2, final_step, final_role) == ("approved", 2, None)

    # Reject at Step 1 immediately closes workflow
    st_rej, rej_step, rej_role, _ = resolve_workflow_step_progression(
        steps_jsonb=steps,
        delegation_rules_jsonb=delegation,
        current_step=1,
        decision="reject",
    )
    assert (st_rej, rej_step, rej_role) == ("rejected", 1, None)

    # Post-cutoff expense rolls Dec 2026 forward to Jan 2027 when Dec 2026 is locked
    assert resolve_open_reimbursement_period(
        ref_year=2026,
        ref_month=12,
        locked_periods={(2026, 11), (2026, 12)},
    ) == (2027, 1)


def test_bug109_111_112_terraform_alb_tls_ci_migration0007_and_auth_me_contract() -> None:
    assert "employee_id" in AuthMeResponse.model_fields

    repo_root = Path(__file__).resolve().parents[3]
    tf_main = (repo_root / "infra" / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert 'resource "aws_lb" "public"' in tf_main
    assert "?ssl_cert_reqs=CERT_REQUIRED" in tf_main

    ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "lint_migrations.py" in ci_yml
    assert "tsc --noEmit" in ci_yml
    assert "terraform validate" in ci_yml

    mig_0007 = (
        repo_root
        / "apps"
        / "api"
        / "alembic"
        / "versions"
        / "20261218_0007_sprint8_audit_hardening.py"
    ).read_text(encoding="utf-8")
    assert "WHERE (deleted_at IS NULL)" in mig_0007
    assert "fk_departments_head_emp" in mig_0007

    api_client_ts = (repo_root / "apps" / "web" / "src" / "lib" / "api-client.ts").read_text(
        encoding="utf-8"
    )
    assert "/auth/refresh" in api_client_ts
