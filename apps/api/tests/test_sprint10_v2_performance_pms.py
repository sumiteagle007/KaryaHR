"""Sprint 10 (Version 2) unit & contract tests: Core Performance Management (REQ-PMS-001..003)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from src.core.exceptions import ConflictError, ValidationError
from src.core.models import Base
from src.employees.models import Employee
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES
from src.main import app  # noqa: F401  # Registers all ORM models on Base.metadata
from src.performance.engine import (
    compute_goal_progress_pct,
    compute_increment_ctc,
    compute_weighted_goal_score,
    resolve_rating_band,
    validate_cycle_status_transition,
    validate_goal_weightage_budget,
)
from src.performance.models import AppraisalFeedbackNote, AppraisalReview, PerformanceCycle
from src.performance.service import _to_review_response


def test_cycle_lifecycle_state_machine() -> None:
    assert validate_cycle_status_transition("draft", "goal_setting") == "goal_setting"
    assert validate_cycle_status_transition("goal_setting", "review_open") == "review_open"
    assert validate_cycle_status_transition("review_open", "calibration") == "calibration"
    assert validate_cycle_status_transition("calibration", "published") == "published"
    assert validate_cycle_status_transition("published", "closed") == "closed"

    with pytest.raises(ConflictError) as closed_err:
        validate_cycle_status_transition("closed", "published")
    assert closed_err.value.code == "CYCLE_ALREADY_CLOSED"

    with pytest.raises(ConflictError) as back_err:
        validate_cycle_status_transition("calibration", "goal_setting")
    assert back_err.value.code == "CYCLE_BACKWARD_TRANSITION_BLOCKED"

    with pytest.raises(ValidationError) as unknown_err:
        validate_cycle_status_transition("draft", "archived")
    assert unknown_err.value.code == "INVALID_CYCLE_STATUS"


def test_goal_weightage_budget_and_progress_math() -> None:
    total = validate_goal_weightage_budget(
        [Decimal("35.00"), Decimal("40.00")],
        Decimal("25.00"),
    )
    assert total == Decimal("100.00")

    with pytest.raises(ConflictError) as over_err:
        validate_goal_weightage_budget(
            [Decimal("60.00"), Decimal("30.00")],
            Decimal("15.00"),
        )
    assert over_err.value.code == "WEIGHTAGE_EXCEEDS_100"

    with pytest.raises(ValidationError) as zero_err:
        validate_goal_weightage_budget([], Decimal("0.00"))
    assert zero_err.value.code == "INVALID_GOAL_WEIGHTAGE"

    assert compute_goal_progress_pct(Decimal("45.00"), Decimal("60.00")) == Decimal("75.00")
    assert compute_goal_progress_pct(Decimal("150.00"), Decimal("100.00")) == Decimal("100.00")
    assert compute_goal_progress_pct(Decimal("0.00"), Decimal("100.00")) == Decimal("0.00")

    with pytest.raises(ValidationError) as tgt_err:
        compute_goal_progress_pct(Decimal("10.00"), Decimal("0.00"))
    assert tgt_err.value.code == "INVALID_GOAL_TARGET"


def test_weighted_kpi_scores_scales_and_rating_bands() -> None:
    score_5 = compute_weighted_goal_score(
        [
            (Decimal("50.00"), Decimal("4.50")),
            (Decimal("30.00"), Decimal("4.00")),
            (Decimal("20.00"), Decimal("5.00")),
        ],
        rating_scale_max=5,
    )
    # (225 + 120 + 100) / 100 = 4.45
    assert score_5 == Decimal("4.45")
    assert resolve_rating_band(Decimal("4.60"), rating_scale_max=5) == "outstanding"
    assert resolve_rating_band(Decimal("4.45"), rating_scale_max=5) == "exceeds_expectations"
    assert resolve_rating_band(Decimal("3.20"), rating_scale_max=5) == "meets_expectations"
    assert resolve_rating_band(Decimal("2.30"), rating_scale_max=5) == "needs_improvement"
    assert resolve_rating_band(Decimal("1.50"), rating_scale_max=5) == "unsatisfactory"

    # 10-point scale support
    score_10 = compute_weighted_goal_score(
        [(Decimal("60.00"), Decimal("9.50")), (Decimal("40.00"), Decimal("8.50"))],
        rating_scale_max=10,
    )
    assert score_10 == Decimal("9.10")
    assert resolve_rating_band(score_10, rating_scale_max=10) == "outstanding"

    with pytest.raises(ValidationError) as scale_err:
        compute_weighted_goal_score([(Decimal("100.00"), Decimal("5.50"))], rating_scale_max=5)
    assert scale_err.value.code == "INVALID_PERFORMANCE_RATING"


def test_merit_increment_ctc_calculator() -> None:
    pct, prop = compute_increment_ctc(
        Decimal("1200000.00"),
        increment_pct=Decimal("12.50"),
    )
    assert pct == Decimal("12.50")
    assert prop == Decimal("1350000.00")

    derived_pct, prop2 = compute_increment_ctc(
        Decimal("1200000.00"),
        proposed_annual_ctc=Decimal("1500000.00"),
    )
    assert derived_pct == Decimal("25.00")
    assert prop2 == Decimal("1500000.00")

    with pytest.raises(ConflictError) as cut_err:
        compute_increment_ctc(
            Decimal("1200000.00"),
            proposed_annual_ctc=Decimal("1100000.00"),
        )
    assert cut_err.value.code == "PROPOSED_CTC_BELOW_CURRENT"


def test_rbac_performance_matrix_prerelease_privacy_and_ctc_redaction() -> None:
    templates = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    assert "performance.approve" in templates["company_owner"].permissions
    assert "performance.cycle.manage" in templates["company_admin"].permissions
    assert "emp.compensation.view" not in templates["company_admin"].sensitive_flags
    assert "performance.cycle.manage" in templates["hr_head"].permissions
    assert "performance.approve" in templates["hr_head"].permissions
    assert "performance.view" in templates["payroll_admin"].permissions
    assert "performance.view" in templates["finance_manager"].permissions
    assert "performance.cycle.manage" in templates["dept_head"].permissions
    assert set(templates["dept_head"].permissions) == set(templates["company_admin"].permissions) - {"emp.create"}
    assert templates["dept_head"].default_scope.value == "TENANT_ALL"
    assert "performance.edit" in templates["reporting_manager"].permissions
    assert "performance.feedback" in templates["team_leader"].permissions
    assert "performance.self" in templates["employee"].permissions

    now = datetime.now(UTC)
    uid = uuid.uuid4()
    cycle = PerformanceCycle(
        id=uid,
        tenant_id=uid,
        legal_entity_id=uid,
        code="CYC-2026-FY",
        name="FY 2026-27 Appraisal",
        cycle_type="annual",
        period_start=date(2026, 4, 1),
        period_end=date(2027, 3, 31),
        rating_scale_max=5,
        status="calibration",
        created_at=now,
        updated_at=now,
    )
    emp = Employee(
        id=uid,
        tenant_id=uid,
        legal_entity_id=uid,
        branch_id=uid,
        dept_id=uid,
        designation_id=uid,
        emp_code="EMP-0042",
        first_name="Priya",
        last_name="Nair",
        work_email="priya@example.com",
        doj=date(2024, 6, 1),
        employment_type="full_time",
        status="active",
        created_at=now,
        updated_at=now,
    )
    note = AppraisalFeedbackNote(
        id=uid,
        tenant_id=uid,
        review_id=uid,
        author_membership_id=uid,
        feedback_type="team_lead",
        rating=Decimal("4.50"),
        strengths="Strong ownership",
        created_at=now,
        updated_at=now,
    )
    rev = AppraisalReview(
        id=uid,
        tenant_id=uid,
        cycle_id=uid,
        employee_id=uid,
        status="calibrated",
        weighted_goal_score=Decimal("4.40"),
        self_rating=Decimal("4.25"),
        self_achievements="Shipped multi-tenant billing engine",
        manager_rating=Decimal("4.50"),
        manager_feedback="Consistently exceeds bar",
        calibrated_rating=Decimal("4.50"),
        final_band_code="outstanding",
        promotion_recommended=True,
        increment_pct=Decimal("15.00"),
        proposed_annual_ctc=Decimal("2300000.00"),
        comp_effective_from=date(2027, 4, 1),
        comp_revision_applied=False,
        created_at=now,
        updated_at=now,
    )

    # 1. Pre-release employee self-view hides all manager/calibrated/CTC/feedback fields
    unreleased_self = _to_review_response(
        rev, cycle, emp, is_unreleased_self_view=True, show_comp=False, notes=[note]
    )
    assert unreleased_self.self_rating == Decimal("4.25")
    assert unreleased_self.manager_rating is None
    assert unreleased_self.manager_feedback is None
    assert unreleased_self.calibrated_rating is None
    assert unreleased_self.final_band_code is None
    assert unreleased_self.promotion_recommended is False
    assert unreleased_self.increment_pct is None
    assert unreleased_self.proposed_annual_ctc is None
    assert unreleased_self.feedback_notes == []

    # 2. Dept Head / Company Admin without emp.compensation.view sees ratings but NOT CTC/increment
    dept_head_view = _to_review_response(
        rev, cycle, emp, is_unreleased_self_view=False, show_comp=False, notes=[note]
    )
    assert dept_head_view.calibrated_rating == Decimal("4.50")
    assert dept_head_view.promotion_recommended is True
    assert dept_head_view.increment_pct is None
    assert dept_head_view.proposed_annual_ctc is None
    assert len(dept_head_view.feedback_notes) == 1

    # 3. Once status == "released", employee self-view sees final rating, feedback & own revised CTC
    rev.status = "released"
    released_self = _to_review_response(
        rev, cycle, emp, is_unreleased_self_view=True, show_comp=False, notes=[note]
    )
    assert released_self.calibrated_rating == Decimal("4.50")
    assert released_self.final_band_code == "outstanding"
    assert released_self.manager_feedback == "Consistently exceeds bar"
    assert released_self.proposed_annual_ctc == Decimal("2300000.00")


def test_sprint10_alembic_ddl_and_force_rls_parity() -> None:
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    ddl_tables: set[str] = set()
    rls_tables: set[str] = set()
    for mig in sorted(versions_dir.glob("*.py")):
        src = mig.read_text(encoding="utf-8")
        ddl_tables.update(re.findall(r'op\.create_table\(\s*"([a-z0-9_]+)"', src))
        rls_tables.update(re.findall(r'_enable_force_rls\("([a-z0-9_]+)"\)', src))

    orm_tables = set(Base.metadata.tables.keys())
    assert orm_tables == ddl_tables, f"ORM vs DDL mismatch: {orm_tables ^ ddl_tables}"
    assert len(orm_tables) >= 79

    for sprint10_table in (
        "performance_cycles",
        "performance_goals",
        "appraisal_reviews",
        "appraisal_feedback_notes",
    ):
        assert sprint10_table in rls_tables, f"Missing FORCE RLS on {sprint10_table}"
