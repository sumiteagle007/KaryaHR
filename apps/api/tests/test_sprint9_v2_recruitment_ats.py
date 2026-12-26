"""Sprint 9 (Version 2) unit & contract tests: Recruitment, ATS, Scorecards, Careers & Offers."""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from src.core.exceptions import ConflictError, ForbiddenError, ValidationError
from src.core.models import Base
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES
from src.main import app  # noqa: F401  # Ensures all ORM models are registered on Base.metadata
from src.recruitment.engine import (
    compute_scorecard_summary,
    evaluate_offer_budget_guardrail,
    slugify_job_title,
    validate_ctc_budget_range,
    validate_pipeline_stage_transition,
    verify_offer_portal_token,
)
from src.recruitment.models import Candidate, JobOffer, JobRequisition
from src.recruitment.service import (
    _to_candidate_response,
    _to_offer_response,
    _to_req_response,
)


def test_slugify_and_ctc_budget_validation() -> None:
    slug = slugify_job_title("Senior Full-Stack Engineer (India)", "A1B2C3")
    assert slug == "senior-full-stack-engineer-india-a1b2c3"

    # Valid range & open bounds
    validate_ctc_budget_range(Decimal("1200000.00"), Decimal("1800000.00"))
    validate_ctc_budget_range(None, Decimal("1800000.00"))
    validate_ctc_budget_range(None, None)

    # Inverted bounds rejected
    with pytest.raises(ValidationError) as exc_info:
        validate_ctc_budget_range(Decimal("2000000.00"), Decimal("1500000.00"))
    assert exc_info.value.code == "INVALID_BUDGET_RANGE"

    # Negative bound rejected
    with pytest.raises(ValidationError):
        validate_ctc_budget_range(Decimal("-1.00"), Decimal("100000.00"))


def test_pipeline_stage_transitions_and_guards() -> None:
    assert (
        validate_pipeline_stage_transition(
            current_stage="applied",
            target_stage="Screening",
        )
        == "screening"
    )

    # Rejecting requires mandatory >=3-char reason
    with pytest.raises(ValidationError) as rej_err:
        validate_pipeline_stage_transition(
            current_stage="interview",
            target_stage="rejected",
            rejection_reason="  ",
        )
    assert rej_err.value.code == "REJECTION_REASON_REQUIRED"

    assert (
        validate_pipeline_stage_transition(
            current_stage="interview",
            target_stage="rejected",
            rejection_reason="Compensation above band",
        )
        == "rejected"
    )

    # Hired candidates are locked against backward regression
    with pytest.raises(ConflictError) as hired_err:
        validate_pipeline_stage_transition(
            current_stage="hired",
            target_stage="interview",
        )
    assert hired_err.value.code == "CANDIDATE_ALREADY_HIRED"

    # Unknown pipeline stage rejected
    with pytest.raises(ValidationError) as stage_err:
        validate_pipeline_stage_transition(
            current_stage="applied",
            target_stage="ceo_coffee_chat",
        )
    assert stage_err.value.code == "INVALID_PIPELINE_STAGE"


def test_decimal_scorecard_aggregation_and_bounds() -> None:
    overall, comp_avg = compute_scorecard_summary(
        [Decimal("4.50"), Decimal("4.00"), Decimal("4.25")],
        [
            {"technical": Decimal("4.50"), "culture_add": Decimal("4.00")},
            {"technical": Decimal("4.00"), "culture_add": Decimal("4.50")},
            {"technical": Decimal("4.50")},
        ],
    )
    assert overall == Decimal("4.25")
    assert comp_avg == {
        "culture_add": Decimal("4.25"),
        "technical": Decimal("4.33"),
    }

    with pytest.raises(ValidationError) as bound_err:
        compute_scorecard_summary([Decimal("5.50")])
    assert bound_err.value.code == "INVALID_SCORECARD_RATING"

    with pytest.raises(ValidationError) as comp_bound_err:
        compute_scorecard_summary([Decimal("4.00")], [{"technical": Decimal("0.50")}])
    assert comp_bound_err.value.code == "INVALID_SCORECARD_RATING"


def test_offer_budget_guardrail_and_portal_token_verification() -> None:
    assert (
        evaluate_offer_budget_guardrail(
            offered_annual_ctc=Decimal("1600000.00"),
            budget_max_ctc=Decimal("1800000.00"),
        )
        == []
    )

    warnings = evaluate_offer_budget_guardrail(
        offered_annual_ctc=Decimal("1950000.00"),
        budget_max_ctc=Decimal("1800000.00"),
    )
    assert warnings == ["OFFER_EXCEEDS_REQUISITION_BUDGET:excess_inr=150000.00"]

    with pytest.raises(ConflictError) as block_err:
        evaluate_offer_budget_guardrail(
            offered_annual_ctc=Decimal("1950000.00"),
            budget_max_ctc=Decimal("1800000.00"),
            hard_block_over_budget=True,
        )
    assert block_err.value.code == "OFFER_OVER_BUDGET"

    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    raw_tok = "cand_offer_token_secret_1234567890"
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()

    # Valid open offer token succeeds
    verify_offer_portal_token(
        raw_token=raw_tok,
        expected_token_hash=tok_hash,
        offer_expires_at=now + timedelta(days=7),
        status="sent",
        now=now,
    )

    # Invalid token blocked
    with pytest.raises(ForbiddenError) as bad_tok:
        verify_offer_portal_token(
            raw_token="wrong_token_0000000000000",
            expected_token_hash=tok_hash,
            offer_expires_at=now + timedelta(days=7),
            status="sent",
            now=now,
        )
    assert bad_tok.value.code == "OFFER_TOKEN_INVALID"

    # Expired offer blocked
    with pytest.raises(ForbiddenError) as exp_err:
        verify_offer_portal_token(
            raw_token=raw_tok,
            expected_token_hash=tok_hash,
            offer_expires_at=now - timedelta(minutes=1),
            status="sent",
            now=now,
        )
    assert exp_err.value.code == "OFFER_EXPIRED"

    # Replayed response on already-accepted offer blocked
    with pytest.raises(ConflictError) as replay_err:
        verify_offer_portal_token(
            raw_token=raw_tok,
            expected_token_hash=tok_hash,
            offer_expires_at=now + timedelta(days=7),
            status="accepted",
            now=now,
        )
    assert replay_err.value.code == "OFFER_NOT_OPEN"


def test_rbac_recruitment_matrix_and_ctc_redaction() -> None:
    templates = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}
    assert "recruitment.approve" in templates["company_owner"].permissions
    assert "recruitment.approve" in templates["hr_head"].permissions
    assert "recruitment.view" in templates["dept_head"].permissions
    assert "recruitment.feedback" in templates["dept_head"].permissions
    assert "recruitment.create" not in templates["dept_head"].permissions
    assert "emp.create" not in templates["dept_head"].permissions
    # Per 03-rbac-permission-matrix.md L40: Finance Manager holds V (budget) = view + comp flag
    assert "recruitment.view" in templates["finance_manager"].permissions
    assert "recruitment.approve" not in templates["finance_manager"].permissions
    assert "emp.compensation.view" in templates["finance_manager"].sensitive_flags
    assert "recruitment.referral" in templates["employee"].permissions
    assert "recruitment.feedback" in templates["team_leader"].permissions

    # Company Admin & HR Executive lack emp.compensation.view sensitive flag by default
    assert "emp.compensation.view" not in templates["company_admin"].sensitive_flags
    assert "emp.compensation.view" not in templates["hr_executive"].sensitive_flags

    now = datetime.now(UTC)
    uid = uuid.uuid4()
    req = JobRequisition(
        id=uid,
        tenant_id=uid,
        legal_entity_id=uid,
        branch_id=uid,
        dept_id=uid,
        designation_id=uid,
        requested_by_membership_id=uid,
        req_code="REQ-2026-ABC123",
        title="Backend Lead",
        employment_type="full_time",
        headcount=2,
        hired_count=0,
        budget_min_ctc=Decimal("2200000.00"),
        budget_max_ctc=Decimal("2800000.00"),
        justification="Core platform team",
        status="pending_approval",
        created_at=now,
        updated_at=now,
    )
    redacted_req = _to_req_response(req, show_comp=False)
    assert redacted_req.budget_min_ctc is None
    assert redacted_req.budget_max_ctc is None
    visible_req = _to_req_response(req, show_comp=True)
    assert visible_req.budget_max_ctc == Decimal("2800000.00")

    cand = Candidate(
        id=uid,
        tenant_id=uid,
        job_posting_id=uid,
        full_name="Aarav Sharma",
        email="aarav@example.com",
        source="referral",
        total_experience_years=Decimal("5.5"),
        current_ctc=Decimal("1800000.00"),
        expected_ctc=Decimal("2400000.00"),
        stage="interview",
        overall_score=Decimal("4.50"),
        created_at=now,
        updated_at=now,
    )
    redacted_cand = _to_candidate_response(cand, "Backend Lead", show_comp=False)
    assert redacted_cand.current_ctc is None
    assert redacted_cand.expected_ctc is None

    offer = JobOffer(
        id=uid,
        tenant_id=uid,
        candidate_id=uid,
        job_posting_id=uid,
        offer_number="OFF-2026-XYZ789",
        offered_annual_ctc=Decimal("2400000.00"),
        joining_bonus=Decimal("100000.00"),
        proposed_doj=date(2027, 1, 15),
        offer_expires_at=now + timedelta(days=7),
        portal_token_hash="a" * 64,
        letter_body="Offer letter body",
        status="sent",
        created_at=now,
        updated_at=now,
    )
    redacted_offer = _to_offer_response(
        offer, cand_name="Aarav Sharma", job_title="Backend Lead", show_comp=False
    )
    assert redacted_offer.offered_annual_ctc is None
    assert redacted_offer.joining_bonus is None


def test_sprint9_alembic_ddl_and_force_rls_parity() -> None:
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    ddl_tables: set[str] = set()
    rls_tables: set[str] = set()
    for mig in sorted(versions_dir.glob("*.py")):
        src = mig.read_text(encoding="utf-8")
        ddl_tables.update(re.findall(r'op\.create_table\(\s*"([a-z0-9_]+)"', src))
        rls_tables.update(re.findall(r'_enable_force_rls\("([a-z0-9_]+)"\)', src))

    orm_tables = set(Base.metadata.tables.keys())
    assert orm_tables == ddl_tables, f"ORM vs DDL mismatch: {orm_tables ^ ddl_tables}"
    assert len(orm_tables) >= 75

    for sprint9_table in (
        "job_requisitions",
        "job_postings",
        "candidates",
        "candidate_interviews",
        "job_offers",
    ):
        assert sprint9_table in rls_tables, f"Missing FORCE RLS on {sprint9_table}"
