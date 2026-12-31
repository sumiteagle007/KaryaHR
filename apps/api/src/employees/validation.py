"""Pure domain validation & RBAC sensitive-field filtering helpers for Employee Management."""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta

from src.core.exceptions import ConflictError, FieldError, ValidationError
from src.employees.schemas import CompHistoryItem, DocumentItem, SensitiveOutput

_AADHAAR_DIGITS_RE = re.compile(r"^\d{12}$")
_LAST4_RE = re.compile(r"^\d{4}$")
_EMP_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,63}$")
MANAGER_EDIT_ROLES = frozenset(
    {"company_owner", "company_admin", "dept_head", "hr_head", "hr_executive"}
)
# Full employee-detail edits. CEO is not a workspace role; Company Owner is the existing equivalent.
# HR maps to HR Executive; HR Manager maps to HR Head.
FULL_EMPLOYEE_EDIT_ROLES = frozenset({"company_owner", "hr_head", "hr_executive"})
FULL_EMPLOYEE_EDIT_FIELDS = frozenset(
    {
        "work_email",
        "dob",
        "gender",
        "employment_type",
        "status",
        "doj",
        "probation_end_date",
        "legal_entity_id",
        "branch_id",
        "dept_id",
        "designation_id",
        "grade_id",
        "cost_center_id",
        "pay_group_id",
        "sensitive",
        "contacts",
        "job_effective_from",
        "job_change_reason",
    }
)


def normalize_emp_code(raw: str) -> str:
    """Validate and normalize an employee code such as EMP-001."""
    code = raw.strip().upper()
    if not _EMP_CODE_RE.fullmatch(code):
        raise ValidationError(
            "Employee code must be 2 to 64 letters, numbers, dots, slashes, underscores, or hyphens.",
            code="INVALID_EMP_CODE",
        )
    return code


def validate_no_reporting_cycle(
    employee_id: uuid.UUID,
    proposed_manager_id: uuid.UUID | None,
    manager_map: dict[uuid.UUID, uuid.UUID | None],
) -> None:
    """Reject self-management or multi-hop reporting cycles (A -> B -> C -> A)."""
    if proposed_manager_id is None:
        return
    if proposed_manager_id == employee_id:
        raise ConflictError("An employee cannot report to themselves.", code="REPORTING_CYCLE")

    visited: set[uuid.UUID] = {employee_id}
    cursor: uuid.UUID | None = proposed_manager_id
    while cursor is not None:
        if cursor in visited:
            raise ConflictError(
                "Circular reporting hierarchy detected between managers.",
                code="REPORTING_CYCLE",
            )
        visited.add(cursor)
        cursor = manager_map.get(cursor)


def extract_aadhaar_last4(raw_aadhaar: str | None) -> str | None:
    """Validate Aadhaar input and return ONLY the last 4 digits (DPDP minimization)."""
    if raw_aadhaar is None or not raw_aadhaar.strip():
        return None
    digits = re.sub(r"[\s-]+", "", raw_aadhaar.strip())
    if _AADHAAR_DIGITS_RE.match(digits) or _LAST4_RE.match(digits):
        return digits[-4:]
    raise ConflictError(
        "Aadhaar must be 12 digits or the masked last 4 digits.",
        code="INVALID_AADHAAR",
    )


def mask_bank_account(plaintext: str | None) -> str | None:
    """Return masked bank account showing only the last 4 characters."""
    if not plaintext:
        return None
    cleaned = plaintext.strip()
    if len(cleaned) <= 4:
        return "X" * len(cleaned)
    return ("X" * (len(cleaned) - 4)) + cleaned[-4:]


def validate_non_overlapping_effective_date(
    existing_ranges: list[tuple[date, date | None]],
    new_effective_from: date,
) -> date:
    """Validate new revision date and return closing date (new_effective_from - 1 day) for prior open record."""
    for start, end in existing_ranges:
        if end is None:
            if new_effective_from <= start:
                raise ConflictError(
                    f"Effective date {new_effective_from.isoformat()} overlaps or precedes "
                    f"current active record starting {start.isoformat()}.",
                    code="OVERLAPPING_EFFECTIVE_DATE",
                )
        else:
            if start <= new_effective_from <= end:
                raise ConflictError(
                    f"Effective date {new_effective_from.isoformat()} overlaps closed period "
                    f"{start.isoformat()} to {end.isoformat()}.",
                    code="OVERLAPPING_EFFECTIVE_DATE",
                )
    return new_effective_from - timedelta(days=1)


def filter_employee_fields_by_permissions(
    *,
    actor_sensitive_flags: set[str],
    is_self: bool,
    raw_pan: str | None,
    aadhaar_last4: str | None,
    uan: str | None,
    esic_no: str | None,
    raw_bank_account: str | None,
    bank_ifsc: str | None,
    bank_name: str | None,
    comp_history: list[CompHistoryItem],
    documents: list[DocumentItem],
) -> tuple[SensitiveOutput | None, list[CompHistoryItem] | None, list[DocumentItem]]:
    """Enforce Deliverable 4 Section 3 sensitive field-level & document-class guardrails."""
    can_view_comp = is_self or ("emp.compensation.view" in actor_sensitive_flags)
    can_view_bank = is_self or ("emp.bank.view" in actor_sensitive_flags)
    can_view_stat = is_self or ("emp.statutory_ids.view" in actor_sensitive_flags)
    can_view_kyc = is_self or ("emp.documents.kyc" in actor_sensitive_flags)
    can_view_tax = is_self or ("emp.documents.tax_proofs" in actor_sensitive_flags)

    sensitive_out: SensitiveOutput | None = None
    if can_view_bank or can_view_stat:
        sensitive_out = SensitiveOutput(
            pan=raw_pan if can_view_stat else None,
            aadhaar_last4=aadhaar_last4 if can_view_stat else None,
            uan=uan if can_view_stat else None,
            esic_no=esic_no if can_view_stat else None,
            bank_account_masked=mask_bank_account(raw_bank_account) if can_view_bank else None,
            bank_ifsc=bank_ifsc if can_view_bank else None,
            bank_name=bank_name if can_view_bank else None,
        )

    filtered_comp = comp_history if can_view_comp else None

    filtered_docs: list[DocumentItem] = []
    for doc in documents:
        if doc.sensitivity_class == "kyc" and not can_view_kyc:
            continue
        if doc.sensitivity_class == "tax_proofs" and not can_view_tax:
            continue
        filtered_docs.append(doc)

    return sensitive_out, filtered_comp, filtered_docs


__all__ = [
    "FieldError",
    "extract_aadhaar_last4",
    "filter_employee_fields_by_permissions",
    "mask_bank_account",
    "validate_no_reporting_cycle",
    "normalize_emp_code",
    "MANAGER_EDIT_ROLES",
    "FULL_EMPLOYEE_EDIT_ROLES",
    "FULL_EMPLOYEE_EDIT_FIELDS",
    "validate_non_overlapping_effective_date",
]
