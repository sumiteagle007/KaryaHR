"""Pure Decimal Accounting JV Balancer, Direct Payout Adapters, SSRF-Safe Webhooks & SSO Engine."""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import re
import secrets
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urlencode, urlparse
from xml.sax.saxutils import escape as xml_escape

from src.core.csv_safe import sanitize_csv_cell
from src.core.exceptions import ConflictError, ForbiddenError, ValidationError
from src.integrations.schemas import JournalVoucherLine

ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")

_IFSC_STRICT_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_INDIA_MOBILE_RE = re.compile(r"^(?:\+91)?([6-9]\d{9})$")
_E164_GENERIC_RE = re.compile(r"^\+[1-9]\d{7,14}$")

ALLOWED_WEBHOOK_EVENTS: frozenset[str] = frozenset(
    {
        "employee.created",
        "employee.exited",
        "leave.approved",
        "attendance.cutoff_locked",
        "payroll.run.finalized",
        "recruitment.offer.accepted",
        "performance.appraisal.released",
        "webhook.ping",
    }
)

# Maps each Public REST API scope -> (required_permission, optional_required_sensitive_flag)
API_SCOPE_REQUIREMENTS: dict[str, tuple[str, str | None]] = {
    "employees:read": ("emp.view", None),
    "attendance:read": ("attendance.view", None),
    "attendance:write": ("attendance.edit", None),
    "leave:read": ("leave.view", None),
    "reports:read": ("reports.view", None),
    "payroll:read": ("payroll.run.view", "payroll.run.view"),
}

DEFAULT_LEDGER_NAMES: dict[str, tuple[str, str]] = {
    "BASIC": ("Salaries & Wages - Basic", "5101"),
    "HRA": ("Salaries & Wages - HRA", "5102"),
    "SPECIAL_ALLOWANCE": ("Salaries & Wages - Special Allowance", "5103"),
    "EPF_ER": ("Employer EPF Contribution Expense", "5201"),
    "EPS_ER": ("Employer EPS Contribution Expense", "5202"),
    "EDLI_ER": ("Employer EDLI Contribution Expense", "5203"),
    "ESI_ER": ("Employer ESI Contribution Expense", "5204"),
    "LWF_ER": ("Employer LWF Contribution Expense", "5205"),
    "EPF_EE": ("EPF Payable", "2101"),
    "ESI_EE": ("ESI Payable", "2102"),
    "PT": ("Professional Tax Payable", "2103"),
    "LWF_EE": ("LWF Payable", "2104"),
    "TDS": ("TDS on Salaries Payable", "2105"),
    "LOAN_EMI": ("Employee Loan & Advance Recovery", "1301"),
    "NET_SALARY_PAYABLE": ("Salary Payable (Disbursement Clearing)", "2201"),
    "SALARY_ON_HOLD_PAYABLE": ("Salary On-Hold Liability", "2202"),
}


# ---------------------------------------------------------------------------
# 1. Double-Entry Payroll Journal Voucher (Tally Prime XML & Zoho Books CSV)
# ---------------------------------------------------------------------------
def build_balanced_payroll_jv(
    *,
    earnings_by_code: dict[str, Decimal],
    deductions_by_code: dict[str, Decimal],
    employer_statutory_by_code: dict[str, Decimal],
    net_payable_ready: Decimal,
    net_payable_on_hold: Decimal,
    custom_ledgers: dict[str, tuple[str, str | None]] | None = None,
) -> tuple[list[JournalVoucherLine], Decimal, Decimal]:
    """Construct double-entry Payroll JV lines and verify Total Debits == Total Credits."""
    cmap = custom_ledgers or {}
    lines: list[JournalVoucherLine] = []

    def _resolve(code: str, fallback_prefix: str) -> tuple[str, str | None]:
        if code in cmap:
            return cmap[code]
        if code in DEFAULT_LEDGER_NAMES:
            lname, acode = DEFAULT_LEDGER_NAMES[code]
            return lname, acode
        return f"{fallback_prefix} - {code}", None

    # DEBITS: Gross Earnings + Employer Statutory Expense
    for code, raw_amt in sorted(earnings_by_code.items()):
        amt = raw_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if amt > ZERO:
            lname, acode = _resolve(code, "Salaries & Wages")
            lines.append(
                JournalVoucherLine(
                    component_code=code,
                    ledger_name=lname,
                    account_code=acode,
                    entry_side="debit",
                    amount=amt,
                )
            )

    for code, raw_amt in sorted(employer_statutory_by_code.items()):
        amt = raw_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if amt > ZERO:
            lname, acode = _resolve(code, "Employer Statutory Expense")
            lines.append(
                JournalVoucherLine(
                    component_code=code,
                    ledger_name=lname,
                    account_code=acode,
                    entry_side="debit",
                    amount=amt,
                )
            )

    # CREDITS: Employee Deductions + Employer Statutory Payables + Ready Net + Held Net
    for code, raw_amt in sorted(deductions_by_code.items()):
        amt = raw_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if amt > ZERO:
            lname, acode = _resolve(code, "Payroll Deduction Payable")
            lines.append(
                JournalVoucherLine(
                    component_code=code,
                    ledger_name=lname,
                    account_code=acode,
                    entry_side="credit",
                    amount=amt,
                )
            )

    for code, raw_amt in sorted(employer_statutory_by_code.items()):
        amt = raw_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if amt > ZERO:
            liab_code = f"{code}_PAYABLE"
            if liab_code in cmap:
                lname, acode = cmap[liab_code]
            else:
                lname, acode = f"Statutory Liability - {code}", "2190"
            lines.append(
                JournalVoucherLine(
                    component_code=liab_code,
                    ledger_name=lname,
                    account_code=acode,
                    entry_side="credit",
                    amount=amt,
                )
            )

    ready_q = net_payable_ready.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if ready_q > ZERO:
        lname, acode = _resolve("NET_SALARY_PAYABLE", "Salary Payable")
        lines.append(
            JournalVoucherLine(
                component_code="NET_SALARY_PAYABLE",
                ledger_name=lname,
                account_code=acode,
                entry_side="credit",
                amount=ready_q,
            )
        )

    hold_q = net_payable_on_hold.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if hold_q > ZERO:
        lname, acode = _resolve("SALARY_ON_HOLD_PAYABLE", "Salary On-Hold Liability")
        lines.append(
            JournalVoucherLine(
                component_code="SALARY_ON_HOLD_PAYABLE",
                ledger_name=lname,
                account_code=acode,
                entry_side="credit",
                amount=hold_q,
            )
        )

    total_debits = sum((ln.amount for ln in lines if ln.entry_side == "debit"), ZERO)
    total_credits = sum((ln.amount for ln in lines if ln.entry_side == "credit"), ZERO)

    if total_debits != total_credits:
        raise ConflictError(
            f"Unbalanced Payroll Journal Voucher: Debits (₹{total_debits}) != Credits (₹{total_credits}).",
            code="UNBALANCED_JOURNAL_VOUCHER",
        )
    return lines, total_debits, total_credits


def render_tally_prime_xml(
    *,
    company_name: str,
    voucher_number: str,
    voucher_date: date,
    narration: str,
    lines: list[JournalVoucherLine],
) -> str:
    """Render XML-escaped Tally Prime Journal Voucher import envelope."""
    tally_dt = voucher_date.strftime("%Y%m%d")
    entries_xml: list[str] = []
    for ln in lines:
        # Tally convention: Debit -> ISDEEMEDPOSITIVE=Yes & negative amount; Credit -> No & positive
        is_deemed_pos = "Yes" if ln.entry_side == "debit" else "No"
        signed_amt = f"-{ln.amount:.2f}" if ln.entry_side == "debit" else f"{ln.amount:.2f}"
        entries_xml.append(
            "          <ALLLEDGERENTRIES.LIST>\n"
            f"            <LEDGERNAME>{xml_escape(ln.ledger_name)}</LEDGERNAME>\n"
            f"            <ISDEEMEDPOSITIVE>{is_deemed_pos}</ISDEEMEDPOSITIVE>\n"
            f"            <AMOUNT>{signed_amt}</AMOUNT>\n"
            "          </ALLLEDGERENTRIES.LIST>"
        )

    joined_entries = "\n".join(entries_xml)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<ENVELOPE>\n"
        "  <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>\n"
        "  <BODY>\n"
        "    <IMPORTDATA>\n"
        "      <REQUESTDESC>\n"
        "        <REPORTNAME>Vouchers</REPORTNAME>\n"
        f"        <STATICVARIABLES><SVCURRENTCOMPANY>{xml_escape(company_name)}</SVCURRENTCOMPANY>"
        "</STATICVARIABLES>\n"
        "      </REQUESTDESC>\n"
        "      <REQUESTDATA>\n"
        '        <TALLYMESSAGE xmlns:UDF="TallyUDF">\n'
        '          <VOUCHER VCHTYPE="Journal" ACTION="Create">\n'
        f"            <DATE>{tally_dt}</DATE>\n"
        "            <VOUCHERTYPENAME>Journal</VOUCHERTYPENAME>\n"
        f"            <VOUCHERNUMBER>{xml_escape(voucher_number)}</VOUCHERNUMBER>\n"
        f"            <NARRATION>{xml_escape(narration)}</NARRATION>\n"
        f"{joined_entries}\n"
        "          </VOUCHER>\n"
        "        </TALLYMESSAGE>\n"
        "      </REQUESTDATA>\n"
        "    </IMPORTDATA>\n"
        "  </BODY>\n"
        "</ENVELOPE>\n"
    )


def render_zoho_books_jv_csv(
    *,
    voucher_number: str,
    voucher_date: date,
    narration: str,
    lines: list[JournalVoucherLine],
) -> str:
    """Render Zoho Books Manual Journal CSV import format."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "Journal Date",
            "Reference Number",
            "Notes",
            "Account",
            "Account Code",
            "Debit",
            "Credit",
        ]
    )
    dt_iso = voucher_date.isoformat()
    for ln in lines:
        debit_str = f"{ln.amount:.2f}" if ln.entry_side == "debit" else "0.00"
        credit_str = f"{ln.amount:.2f}" if ln.entry_side == "credit" else "0.00"
        writer.writerow(
            [
                dt_iso,
                voucher_number,
                sanitize_csv_cell(narration),
                sanitize_csv_cell(ln.ledger_name),
                ln.account_code or "",
                debit_str,
                credit_str,
            ]
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 2. Direct Bank-API Auto-Disbursal Payload Builder (RazorpayX & Cashfree)
# ---------------------------------------------------------------------------
def build_direct_payout_payload(
    *,
    provider: str,
    source_account: str,
    run_id_hex: str,
    pay_period_label: str,
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], Decimal, int, int]:
    """Build idempotent RazorpayX / Cashfree salary payout batch excluding On-Hold items."""
    prov = provider.strip().lower()
    if prov not in {"razorpayx", "cashfree"}:
        raise ValidationError(f"Unsupported payout provider '{provider}'.", code="INVALID_PAYOUT_PROVIDER")

    transfers: list[dict[str, Any]] = []
    total_inr = ZERO
    excluded_holds = 0

    for item in candidates:
        if item.get("payout_status") == "on_hold":
            excluded_holds += 1
            continue
        net = Decimal(str(item["net_pay"])).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if net <= ZERO:
            continue

        acct = str(item.get("bank_account") or "").strip()
        ifsc = str(item.get("bank_ifsc") or "").strip().upper()
        if not acct or not _IFSC_STRICT_RE.match(ifsc):
            raise ConflictError(
                f"Employee {item.get('emp_code')} is missing a valid bank account or IFSC code.",
                code="MISSING_BANK_DETAILS",
            )

        item_hex = str(item["item_id"]).replace("-", "")[:12]
        idem_ref = f"khr_{run_id_hex[:10]}_{item_hex}"
        total_inr += net

        if prov == "razorpayx":
            paise = int((net * Decimal("100")).to_integral_value(rounding=ROUND_HALF_UP))
            transfers.append(
                {
                    "account_number": source_account,
                    "amount": paise,
                    "currency": "INR",
                    "mode": "NEFT",
                    "purpose": "salary",
                    "reference_id": idem_ref,
                    "narration": f"Salary {pay_period_label}"[:30],
                    "beneficiary": {
                        "name": item["emp_name"],
                        "emp_code": item["emp_code"],
                        "ifsc": ifsc,
                        "bank_account": acct,
                    },
                }
            )
        else:
            transfers.append(
                {
                    "transferId": idem_ref,
                    "amount": f"{net:.2f}",
                    "transferMode": "banktransfer",
                    "remarks": f"Salary {pay_period_label}",
                    "beneDetails": {
                        "name": item["emp_name"],
                        "bankAccount": acct,
                        "ifsc": ifsc,
                    },
                }
            )

    batch_payload = {
        "provider": prov,
        "batch_reference_id": f"khr_batch_{run_id_hex[:16]}",
        "source_account": source_account,
        "currency": "INR",
        "total_transfers": len(transfers),
        "total_amount_inr": f"{total_inr:.2f}",
        "transfers": transfers,
    }
    return batch_payload, total_inr, len(transfers), excluded_holds


# ---------------------------------------------------------------------------
# 3. SSRF-Safe Outbound Webhooks, HMAC-SHA256 Signer & Scoped API Keys
# ---------------------------------------------------------------------------
def validate_webhook_target_url(url: str) -> str:
    """Enforce HTTPS and block loopback, RFC-1918 private, link-local & AWS IMDS SSRF targets."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValidationError(
            "Outbound webhook URLs must use HTTPS.",
            code="WEBHOOK_HTTPS_REQUIRED",
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValidationError("Invalid webhook URL hostname.", code="WEBHOOK_INVALID_HOST")

    if host in {"localhost", "metadata.google.internal"} or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        raise ForbiddenError(
            "Internal or loopback webhook destinations are prohibited (SSRF protection).",
            code="WEBHOOK_SSRF_BLOCKED",
        )

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        raise ForbiddenError(
            f"Private/link-local IP destination '{host}' is prohibited (SSRF protection).",
            code="WEBHOOK_SSRF_BLOCKED",
        )
    return cleaned


def validate_webhook_events(events: list[str]) -> list[str]:
    normalized = sorted({e.strip().lower() for e in events if e.strip()})
    if not normalized:
        raise ValidationError("Select at least one webhook event.", code="WEBHOOK_EVENTS_REQUIRED")
    invalid = [e for e in normalized if e not in ALLOWED_WEBHOOK_EVENTS]
    if invalid:
        raise ValidationError(
            f"Unsupported webhook event(s): {', '.join(invalid)}.",
            code="INVALID_WEBHOOK_EVENT",
        )
    return normalized


def sign_webhook_payload(
    signing_key: str,
    timestamp_unix: int,
    payload: dict[str, Any],
) -> tuple[str, str]:
    """Produce canonical JSON and replay-protected HMAC-SHA256 header `t=<ts>,v1=<hex>`."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    signed_input = f"{timestamp_unix}.{canonical}".encode()
    digest = hmac.new(signing_key.encode("utf-8"), signed_input, hashlib.sha256).hexdigest()
    return canonical, f"t={timestamp_unix},v1={digest}"


def verify_webhook_signature(
    signing_key: str,
    raw_body: str,
    signature_header: str,
    *,
    now_unix: int,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify timestamp replay window and constant-time HMAC-SHA256 webhook signature."""
    parts: dict[str, str] = {}
    for segment in signature_header.split(","):
        if "=" in segment:
            k, v = segment.strip().split("=", 1)
            parts[k] = v
    if "t" not in parts or "v1" not in parts:
        return False
    try:
        ts = int(parts["t"])
    except ValueError:
        return False
    if abs(now_unix - ts) > tolerance_seconds:
        return False

    expected = hmac.new(
        signing_key.encode("utf-8"),
        f"{ts}.{raw_body}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, parts["v1"])


def validate_api_key_scopes(
    requested_scopes: list[str],
    *,
    actor_permissions: set[str],
    actor_sensitive_flags: set[str],
) -> list[str]:
    """Validate API key scopes and enforce No-Privilege-Escalation against creator's RBAC."""
    norm = sorted({s.strip().lower() for s in requested_scopes if s.strip()})
    if not norm:
        raise ValidationError("At least one API key scope is required.", code="API_SCOPE_REQUIRED")
    for scope in norm:
        if scope not in API_SCOPE_REQUIREMENTS:
            raise ValidationError(
                f"Unknown API scope '{scope}'.",
                code="INVALID_API_SCOPE",
            )
        req_perm, req_flag = API_SCOPE_REQUIREMENTS[scope]
        if req_perm not in actor_permissions or (
            req_flag is not None and req_flag not in actor_sensitive_flags
        ):
            raise ForbiddenError(
                f"Cannot mint API key with scope '{scope}' exceeding your own permissions.",
                code="API_KEY_SCOPE_ESCALATION_BLOCKED",
            )
    return norm


def mint_scoped_api_key() -> tuple[str, str, str]:
    """Generate `(raw_key, key_prefix, sha256_hash)` for a new Public REST API key."""
    random_part = secrets.token_urlsafe(32)
    raw_key = f"khr_live_{random_part}"
    prefix = raw_key[:16]
    key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return raw_key, prefix, key_hash


# ---------------------------------------------------------------------------
# 4. Custom Report Column Projector, E.164 Phone & Enterprise SSO URL Builder
# ---------------------------------------------------------------------------
def project_custom_report_columns(
    *,
    available_columns: list[str],
    selected_columns: list[str],
    rows: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate requested columns against base report schema and project rows cleanly."""
    clean_cols: list[str] = []
    seen: set[str] = set()
    avail_set = set(available_columns)

    for col in selected_columns:
        c = col.strip()
        if not c or c in seen:
            continue
        if c not in avail_set:
            raise ValidationError(
                f"Column '{c}' is not available in base dataset ({', '.join(available_columns)}).",
                code="INVALID_CUSTOM_REPORT_COLUMN",
            )
        seen.add(c)
        clean_cols.append(c)

    if not clean_cols:
        raise ValidationError("Select at least one valid report column.", code="EMPTY_REPORT_COLUMNS")

    projected = [{c: row.get(c) for c in clean_cols} for row in rows]
    return clean_cols, projected


def normalize_e164_phone(phone: str) -> str:
    """Normalize Indian 10-digit or international E.164 mobile numbers for SMS/WhatsApp."""
    compact = re.sub(r"[\s\-()]+", "", phone.strip())
    m_in = _INDIA_MOBILE_RE.match(compact)
    if m_in:
        return f"+91{m_in.group(1)}"
    if _E164_GENERIC_RE.match(compact):
        return compact
    raise ValidationError(
        "Invalid recipient mobile number; provide a 10-digit Indian mobile or E.164 (+...) number.",
        code="INVALID_E164_PHONE",
    )


def build_sso_authorization_url(
    *,
    authorization_endpoint: str,
    client_id: str,
    redirect_uri: str,
    email: str,
    allowed_domains: list[str],
) -> tuple[str, str, str, str]:
    """Validate user email domain against IdP allowlist and construct a PKCE-bound OIDC redirect URL."""
    validate_webhook_target_url(authorization_endpoint)
    domain = email.strip().lower().split("@")[-1]
    norm_domains = {d.strip().lower().lstrip("@") for d in allowed_domains if d.strip()}
    if domain not in norm_domains:
        raise ForbiddenError(
            f"Email domain '{domain}' is not authorized for this Enterprise SSO provider.",
            code="SSO_DOMAIN_NOT_ALLOWED",
        )

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = hashlib.sha256(verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(challenge).decode("ascii").rstrip("=")
    params = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid email profile",
            "login_hint": email.strip().lower(),
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    sep = "&" if "?" in authorization_endpoint else "?"
    return f"{authorization_endpoint}{sep}{params}", state, nonce, verifier
