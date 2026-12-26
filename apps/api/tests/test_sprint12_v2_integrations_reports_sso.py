"""Sprint 12 (Version 2) unit & contract tests: Finance JV Sync, Webhooks, API Keys, Custom Reports & SSO."""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.core.exceptions import ConflictError, ForbiddenError, ValidationError
from src.core.models import Base
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES
from src.integrations.engine import (
    build_balanced_payroll_jv,
    build_direct_payout_payload,
    build_sso_authorization_url,
    mint_scoped_api_key,
    normalize_e164_phone,
    project_custom_report_columns,
    render_tally_prime_xml,
    render_zoho_books_jv_csv,
    sign_webhook_payload,
    validate_api_key_scopes,
    validate_webhook_target_url,
    verify_webhook_signature,
)
from src.main import app  # noqa: F401  # Registers all ORM models on Base.metadata


def test_double_entry_payroll_jv_balancing_tally_xml_and_zoho_csv() -> None:
    # Gross = 100000 + 40000 + 20000 = 160000
    # Deductions = 1800 + 200 + 12000 = 14000 -> Net = 146000 (110000 ready + 36000 on_hold)
    # Employer Statutory = 1800 + 500 = 2300 -> Total Debits = Total Credits = 162300.00
    lines, dr, cr = build_balanced_payroll_jv(
        earnings_by_code={
            "BASIC": Decimal("100000.00"),
            "HRA": Decimal("40000.00"),
            "SPECIAL_ALLOWANCE": Decimal("20000.00"),
        },
        deductions_by_code={
            "EPF_EE": Decimal("1800.00"),
            "PT": Decimal("200.00"),
            "TDS": Decimal("12000.00"),
        },
        employer_statutory_by_code={
            "EPF_ER": Decimal("1800.00"),
            "EDLI_ER": Decimal("500.00"),
        },
        net_payable_ready=Decimal("110000.00"),
        net_payable_on_hold=Decimal("36000.00"),
    )
    assert dr == Decimal("162300.00")
    assert cr == Decimal("162300.00")

    tally_xml = render_tally_prime_xml(
        company_name="Acme & Sons <India> Pvt Ltd",
        voucher_number="JV-PAY-202612-ABC123",
        voucher_date=date(2026, 12, 31),
        narration="Dec 2026 Payroll",
        lines=lines,
    )
    assert "<ENVELOPE>" in tally_xml
    assert "Acme &amp; Sons &lt;India&gt; Pvt Ltd" in tally_xml
    assert "<ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>" in tally_xml
    assert "<AMOUNT>-100000.00</AMOUNT>" in tally_xml
    assert "<AMOUNT>110000.00</AMOUNT>" in tally_xml

    zoho_csv = render_zoho_books_jv_csv(
        voucher_number="JV-PAY-202612-ABC123",
        voucher_date=date(2026, 12, 31),
        narration="Dec 2026 Payroll",
        lines=lines,
    )
    assert "Journal Date,Reference Number,Notes,Account,Account Code,Debit,Credit" in zoho_csv
    assert "Salary On-Hold Liability,2202,0.00,36000.00" in zoho_csv

    # Unbalanced journal is strictly rejected
    with pytest.raises(ConflictError) as unbal_err:
        build_balanced_payroll_jv(
            earnings_by_code={"BASIC": Decimal("100000.00")},
            deductions_by_code={"PT": Decimal("200.00")},
            employer_statutory_by_code={},
            net_payable_ready=Decimal("99000.00"),  # Missing ₹800!
            net_payable_on_hold=Decimal("0.00"),
        )
    assert unbal_err.value.code == "UNBALANCED_JOURNAL_VOUCHER"


def test_direct_bank_payout_adapters_exclude_on_hold_and_validate_ifsc() -> None:
    run_hex = uuid.uuid4().hex
    candidates = [
        {
            "item_id": uuid.uuid4(),
            "emp_code": "EMP-001",
            "emp_name": "Rohan Das",
            "net_pay": Decimal("72550.50"),
            "payout_status": "ready",
            "bank_account": "00112233445566",
            "bank_ifsc": "HDFC0001234",
        },
        {
            "item_id": uuid.uuid4(),
            "emp_code": "EMP-002",
            "emp_name": "Sneha Iyer",
            "net_pay": Decimal("50010.00"),
            "payout_status": "on_hold",
            "bank_account": "",
            "bank_ifsc": "",
        },
    ]

    rzp_payload, total_inr, ready_cnt, held_cnt = build_direct_payout_payload(
        provider="razorpayx",
        source_account="2323230099112233",
        run_id_hex=run_hex,
        pay_period_label="2026-12",
        candidates=candidates,
    )
    assert ready_cnt == 1
    assert held_cnt == 1
    assert total_inr == Decimal("72550.50")
    assert rzp_payload["transfers"][0]["amount"] == 7255050  # Exact paise integer

    cf_payload, _, _, _ = build_direct_payout_payload(
        provider="cashfree",
        source_account="CF_CORP_01",
        run_id_hex=run_hex,
        pay_period_label="2026-12",
        candidates=candidates,
    )
    assert cf_payload["transfers"][0]["amount"] == "72550.50"

    # Ready employee missing valid IFSC is blocked
    bad_candidates = [
        {
            "item_id": uuid.uuid4(),
            "emp_code": "EMP-003",
            "emp_name": "Invalid IFSC",
            "net_pay": Decimal("45000.00"),
            "payout_status": "ready",
            "bank_account": "1122334455",
            "bank_ifsc": "INVALID123",
        }
    ]
    with pytest.raises(ConflictError) as ifsc_err:
        build_direct_payout_payload(
            provider="razorpayx",
            source_account="2323230099112233",
            run_id_hex=run_hex,
            pay_period_label="2026-12",
            candidates=bad_candidates,
        )
    assert ifsc_err.value.code == "MISSING_BANK_DETAILS"


def test_webhook_ssrf_protection_and_hmac_sha256_replay_verification() -> None:
    assert (
        validate_webhook_target_url("https://hooks.partner-erp.com/v1/karyahr")
        == "https://hooks.partner-erp.com/v1/karyahr"
    )

    with pytest.raises(ValidationError) as http_err:
        validate_webhook_target_url("http://hooks.partner-erp.com/v1/karyahr")
    assert http_err.value.code == "WEBHOOK_HTTPS_REQUIRED"

    for ssrf_url in (
        "https://localhost:8443/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.15/internal",
        "https://192.168.1.20/router",
        "https://169.254.169.254/latest/meta-data/",
        "https://metadata.google.internal/computeMetadata/v1/",
    ):
        with pytest.raises(ForbiddenError) as ssrf_err:
            validate_webhook_target_url(ssrf_url)
        assert ssrf_err.value.code == "WEBHOOK_SSRF_BLOCKED"

    key = "whsec_unit_test_hmac_key_1234567890"
    body, header = sign_webhook_payload(
        key,
        1797900000,
        {"event": "payroll.run.finalized", "run_id": "abc"},
    )
    assert verify_webhook_signature(key, body, header, now_unix=1797900120) is True
    # Tampered payload fails
    assert verify_webhook_signature(key, body + " ", header, now_unix=1797900120) is False
    # Replayed >300s old timestamp fails
    assert verify_webhook_signature(key, body, header, now_unix=1797900600) is False


def test_scoped_api_key_no_privilege_escalation() -> None:
    templates = {t.code: t for t in DEFAULT_ROLE_TEMPLATES}

    # Company Admin cannot mint a payroll:read API key (lacks payroll.run.view + sensitive flag)
    with pytest.raises(ForbiddenError) as esc_err:
        validate_api_key_scopes(
            ["employees:read", "payroll:read"],
            actor_permissions=set(templates["company_admin"].permissions),
            actor_sensitive_flags=set(templates["company_admin"].sensitive_flags),
        )
    assert esc_err.value.code == "API_KEY_SCOPE_ESCALATION_BLOCKED"

    # Company Admin CAN mint non-payroll scopes they hold
    admin_scopes = validate_api_key_scopes(
        ["employees:read", "attendance:write"],
        actor_permissions=set(templates["company_admin"].permissions),
        actor_sensitive_flags=set(templates["company_admin"].sensitive_flags),
    )
    assert admin_scopes == ["attendance:write", "employees:read"]

    # Company Owner CAN mint payroll:read API key
    owner_scopes = validate_api_key_scopes(
        ["payroll:read", "reports:read"],
        actor_permissions=set(templates["company_owner"].permissions),
        actor_sensitive_flags=set(templates["company_owner"].sensitive_flags),
    )
    assert owner_scopes == ["payroll:read", "reports:read"]

    raw_key, prefix, key_hash = mint_scoped_api_key()
    assert raw_key.startswith("khr_live_")
    assert len(prefix) == 16
    assert len(key_hash) == 64


def test_custom_report_projection_e164_phone_and_enterprise_sso_discovery() -> None:
    cols, projected = project_custom_report_columns(
        available_columns=["emp_code", "full_name", "department", "doj"],
        selected_columns=["doj", "emp_code"],
        rows=[{"emp_code": "EMP-01", "full_name": "Aditi", "department": "Eng", "doj": "2025-01-10"}],
    )
    assert cols == ["doj", "emp_code"]
    assert projected == [{"doj": "2025-01-10", "emp_code": "EMP-01"}]

    with pytest.raises(ValidationError) as col_err:
        project_custom_report_columns(
            available_columns=["emp_code", "full_name"],
            selected_columns=["annual_ctc"],
            rows=[],
        )
    assert col_err.value.code == "INVALID_CUSTOM_REPORT_COLUMN"

    assert normalize_e164_phone("98765 43210") == "+919876543210"
    assert normalize_e164_phone("+91-9123456789") == "+919123456789"
    with pytest.raises(ValidationError) as ph_err:
        normalize_e164_phone("12345")
    assert ph_err.value.code == "INVALID_E164_PHONE"

    auth_url, state, _nonce, _verifier = build_sso_authorization_url(
        authorization_endpoint="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        client_id="entra-client-123",
        redirect_uri="https://app.karyahr.in/sso/callback",
        email="arjun@acmeindia.in",
        allowed_domains=["acmeindia.in"],
    )
    assert "client_id=entra-client-123" in auth_url
    assert f"state={state}" in auth_url

    with pytest.raises(ForbiddenError) as dom_err:
        build_sso_authorization_url(
            authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
            client_id="google-client-123",
            redirect_uri="https://app.karyahr.in/sso/callback",
            email="attacker@gmail.com",
            allowed_domains=["acmeindia.in"],
        )
    assert dom_err.value.code == "SSO_DOMAIN_NOT_ALLOWED"


def test_sprint12_alembic_ddl_and_force_rls_parity() -> None:
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    ddl_tables: set[str] = set()
    rls_tables: set[str] = set()
    for mig in sorted(versions_dir.glob("*.py")):
        src = mig.read_text(encoding="utf-8")
        ddl_tables.update(re.findall(r'op\.create_table\(\s*"([a-z0-9_]+)"', src))
        rls_tables.update(re.findall(r'_enable_force_rls\("([a-z0-9_]+)"\)', src))

    orm_tables = set(Base.metadata.tables.keys())
    assert orm_tables == ddl_tables, f"ORM vs DDL mismatch: {orm_tables ^ ddl_tables}"
    assert len(orm_tables) == 104

    for sprint12_table in (
        "accounting_ledger_mappings",
        "public_api_keys",
        "webhook_endpoints",
        "webhook_deliveries",
        "custom_report_definitions",
        "messaging_channel_configs",
        "sso_identity_providers",
    ):
        assert sprint12_table in rls_tables, f"Missing FORCE RLS on {sprint12_table}"
