"""Full employee-detail edit roles and payload coverage."""

from __future__ import annotations

from src.employees.schemas import EmployeeUpdateRequest
from src.employees.validation import FULL_EMPLOYEE_EDIT_FIELDS, FULL_EMPLOYEE_EDIT_ROLES
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES


def test_named_hr_owner_roles_map_to_existing_templates() -> None:
    templates = {template.code: template.name for template in DEFAULT_ROLE_TEMPLATES}
    assert templates["company_owner"] == "Company Owner"
    assert templates["hr_head"] == "HR Head"
    assert templates["hr_executive"] == "HR Executive"
    assert "ceo" not in templates
    assert "hr" not in templates
    assert "hr_manager" not in templates
    assert FULL_EMPLOYEE_EDIT_ROLES == frozenset({"company_owner", "hr_head", "hr_executive"})
    assert "company_admin" not in FULL_EMPLOYEE_EDIT_ROLES
    assert "dept_head" not in FULL_EMPLOYEE_EDIT_ROLES
    assert "employee" not in FULL_EMPLOYEE_EDIT_ROLES
    assert "payroll_admin" not in FULL_EMPLOYEE_EDIT_ROLES


def test_full_edit_payload_accepts_stored_employee_fields() -> None:
    payload = EmployeeUpdateRequest(
        first_name="Priya",
        last_name="Sharma",
        work_email="priya.sharma@acmeindia.in",
        phone="9876543210",
        dob="1994-05-12",
        gender="female",
        employment_type="full_time",
        employee_category="staff",
        status="active",
        doj="2025-04-01",
        probation_end_date="2025-10-01",
        contract_end_date=None,
        custom_fields={"blood_group": "O+"},
        contacts=[
            {
                "record_type": "emergency",
                "name": "Anita Sharma",
                "relation": "mother",
                "phone": "9999999999",
            }
        ],
        sensitive={"pan": "ABCDE1234F", "uan": "100200300400"},
        job_change_reason="transfer",
    )
    dumped = payload.model_dump(exclude_unset=True)
    assert FULL_EMPLOYEE_EDIT_FIELDS.issuperset(
        {
            "work_email",
            "dob",
            "gender",
            "employment_type",
            "status",
            "doj",
            "probation_end_date",
            "sensitive",
            "contacts",
            "job_change_reason",
        }
    )
    assert dumped["work_email"] == "priya.sharma@acmeindia.in"
    assert dumped["status"] == "active"
    assert dumped["contacts"][0]["name"] == "Anita Sharma"
