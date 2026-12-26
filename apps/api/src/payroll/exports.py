"""Statutory Return Formatters (EPF ECR v2, ESI, PT/LWF), Bank NEFT & Encrypted PDF Payslips.

Covers REQ-PAY-004, REQ-PAY-007, and ST-606:
- EPFO ECR v2 `#~#` delimited upload file
- ESIC monthly contribution CSV upload file
- State-wise PT & LWF summary CSV
- Bank NEFT upload CSV (HDFC, ICICI, SBI, AXIS, KOTAK, GENERIC_NEFT) strictly excluding `on_hold`
- Valid PDF-1.4 payslip builder + password derivation formula hint + envelope encryption
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from cryptography.fernet import Fernet

from src.core.csv_safe import sanitize_csv_cell
from src.core.exceptions import ForbiddenError, ValidationError
from src.core.security import decrypt_secret, encrypt_secret

ZERO = Decimal("0.00")


def _rupee_int_str(value: Decimal) -> str:
    """Format Decimal as nearest whole rupee integer string for EPFO ECR / ESIC specs."""
    return str(int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


# ---------------------------------------------------------------------------
# 1. EPFO Electronic Challan-cum-Return (ECR v2 `#~#` format)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EcrMemberRow:
    uan: str
    member_name: str
    gross_wages: Decimal
    epf_wages: Decimal
    eps_wages: Decimal
    edli_wages: Decimal
    ee_pf: Decimal
    er_eps: Decimal
    er_epf_diff: Decimal
    ncp_days: Decimal
    refund_of_advances: Decimal = ZERO


def generate_epf_ecr_txt(rows: list[EcrMemberRow]) -> str:
    """Generate CA-verified EPFO ECR v2 `#~#` text file (11 fields per member)."""
    lines: list[str] = []
    for row in rows:
        if row.ee_pf <= ZERO and row.er_eps <= ZERO and row.er_epf_diff <= ZERO:
            continue
        clean_uan = row.uan.strip()
        if not clean_uan:
            raise ValidationError(f"Missing UAN for EPF-contributing member '{row.member_name}'.")
        clean_name = re.sub(r"[^A-Za-z0-9 .]", "", row.member_name).strip().upper()
        fields = [
            clean_uan,
            clean_name,
            _rupee_int_str(row.gross_wages),
            _rupee_int_str(row.epf_wages),
            _rupee_int_str(row.eps_wages),
            _rupee_int_str(row.edli_wages),
            _rupee_int_str(row.ee_pf),
            _rupee_int_str(row.er_eps),
            _rupee_int_str(row.er_epf_diff),
            _rupee_int_str(row.ncp_days),
            _rupee_int_str(row.refund_of_advances),
        ]
        lines.append("#~#".join(fields))
    return "\n".join(lines) + ("\n" if lines else "")


# ---------------------------------------------------------------------------
# 2. ESIC Monthly Contribution Upload CSV
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EsiMemberRow:
    esic_no: str
    member_name: str
    paid_days: Decimal
    esi_wages: Decimal
    reason_code: str = "0"
    last_working_day: date | None = None


def generate_esi_return_csv(rows: list[EsiMemberRow]) -> str:
    """Generate ESIC monthly return CSV upload file."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "IP Number",
            "IP Name",
            "No of Days for which wages paid/payable during the month",
            "Total Monthly Wages",
            "Reason Code for Zero workings days",
            "Last Working Day",
        ]
    )
    for r in rows:
        if not r.esic_no.strip():
            raise ValidationError(f"Missing ESIC IP Number for member '{r.member_name}'.")
        lwd_str = r.last_working_day.strftime("%d/%m/%Y") if r.last_working_day else ""
        writer.writerow(
            [
                r.esic_no.strip(),
                sanitize_csv_cell(r.member_name.strip()),
                _rupee_int_str(r.paid_days),
                _rupee_int_str(r.esi_wages),
                "0" if r.paid_days > ZERO else (r.reason_code or "1"),
                lwd_str,
            ]
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 3. State-Wise PT & LWF Return Summary CSV
# ---------------------------------------------------------------------------
def generate_pt_lwf_summary_csv(
    records: list[tuple[str, str, Decimal]],
) -> str:
    """Aggregate (state_code, tax_type [PT | LWF_EE | LWF_ER], amount) into upload/challan summary."""
    grouped: dict[tuple[str, str], tuple[int, Decimal]] = {}
    for state_code, tax_type, amount in records:
        if amount <= ZERO:
            continue
        key = (state_code.upper(), tax_type.upper())
        cnt, total = grouped.get(key, (0, ZERO))
        grouped[key] = (cnt + 1, total + amount)

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["State Code", "Component", "Headcount", "Total Amount (INR)"])
    for (st, comp), (cnt, total) in sorted(grouped.items()):
        writer.writerow([st, comp, str(cnt), f"{total:.2f}"])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 4. Bank Transfer NEFT CSV (Excludes On-Hold Items; Supports Off-Cycle Hold Releases)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BankPayoutRow:
    emp_code: str
    beneficiary_name: str
    bank_account_no: str
    bank_ifsc: str
    bank_name: str
    amount: Decimal
    payout_status: str  # ready | on_hold | disbursed
    narration: str


_BANK_HEADERS: dict[str, list[str]] = {
    "HDFC": [
        "Transaction_Type",
        "Beneficiary_Code",
        "Beneficiary_Account",
        "Amount",
        "Beneficiary_Name",
        "IFSC",
        "Narration",
    ],
    "ICICI": [
        "Payment_Mode",
        "Emp_Code",
        "Credit_Account_No",
        "Amount",
        "Beneficiary_Name",
        "IFSC_Code",
        "Remarks",
    ],
    "SBI": ["Mode", "Emp_ID", "Account_Number", "Amount", "Name", "IFSC", "Narration"],
    "AXIS": ["Pay_Mode", "Beneficiary_ID", "Account_No", "Amount", "Beneficiary_Name", "IFSC", "Particulars"],
    "KOTAK": [
        "Product_Code",
        "Emp_Code",
        "Beneficiary_Acc_No",
        "Instrument_Amount",
        "Beneficiary_Name",
        "IFSC",
        "Narration",
    ],
    "GENERIC_NEFT": [
        "Mode",
        "Emp_Code",
        "Account_Number",
        "Amount",
        "Beneficiary_Name",
        "IFSC",
        "Bank_Name",
        "Narration",
    ],
}


def generate_bank_neft_csv(
    rows: list[BankPayoutRow],
    *,
    bank_format: str = "GENERIC_NEFT",
    include_released_holds: bool = False,
) -> tuple[str, int, Decimal]:
    """Generate bank NEFT CSV strictly excluding `on_hold` rows; returns (csv, count, total_inr)."""
    fmt = bank_format.strip().upper()
    if fmt not in _BANK_HEADERS:
        raise ValidationError(f"Unsupported bank_format '{bank_format}'.")

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_BANK_HEADERS[fmt])

    count = 0
    total_amount = ZERO
    for row in rows:
        if row.payout_status == "on_hold" and not include_released_holds:
            continue
        if row.amount <= ZERO:
            continue
        if not row.bank_account_no.strip() or not row.bank_ifsc.strip():
            raise ValidationError(f"Missing bank account or IFSC for '{row.emp_code}'.")

        mode = "NEFT"
        amt_str = f"{row.amount:.2f}"
        if fmt == "GENERIC_NEFT":
            writer.writerow(
                [
                    mode,
                    row.emp_code,
                    row.bank_account_no.strip(),
                    amt_str,
                    sanitize_csv_cell(row.beneficiary_name.strip()),
                    row.bank_ifsc.strip().upper(),
                    row.bank_name.strip(),
                    row.narration.strip(),
                ]
            )
        else:
            writer.writerow(
                [
                    mode,
                    row.emp_code,
                    row.bank_account_no.strip(),
                    amt_str,
                    sanitize_csv_cell(row.beneficiary_name.strip()),
                    row.bank_ifsc.strip().upper(),
                    row.narration.strip(),
                ]
            )
        count += 1
        total_amount += row.amount

    return buf.getvalue(), count, total_amount


# ---------------------------------------------------------------------------
# 5. Deterministic PDF-1.4 Payslip Builder + Password Formula Protection
# ---------------------------------------------------------------------------
PAYSLIP_UNLOCK_FORMULA_TEXT = (
    "First 4 letters of PAN (or First Name if no PAN) in UPPERCASE + Birth DDMM (or 0101)"
)


def derive_payslip_password(*, pan_plain: str | None, first_name: str, dob: date | None) -> tuple[str, str]:
    """Derive employee payslip password and return (password, safe_formula_hint_for_email)."""
    source = (pan_plain or "").strip().upper()
    alpha = re.sub(r"[^A-Z0-9]", "", source)
    if len(alpha) < 4:
        alpha = re.sub(r"[^A-Z]", "", first_name.upper()).ljust(4, "X")
    prefix = alpha[:4]
    ddmm = dob.strftime("%d%m") if dob is not None else "0101"
    return f"{prefix}{ddmm}", PAYSLIP_UNLOCK_FORMULA_TEXT


def _pdf_escape(text: str) -> str:
    ascii_safe = text.encode("ascii", "replace").decode("ascii")
    return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_payslip_pdf_bytes(snapshot: dict[str, Any], *, company_name: str) -> bytes:
    """Render a self-contained, standards-compliant PDF-1.4 payslip from frozen snapshot JSONB."""
    lines_text: list[str] = [
        f"{company_name} - MONTHLY PAYSLIP ({snapshot.get('pay_year')}-{int(snapshot.get('pay_month', 1)):02d})",
    ]
    watermark = snapshot.get("watermark")
    if watermark:
        lines_text.append(f"*** {watermark} ***")

    emp_header = (
        f"Employee: {snapshot.get('emp_name')} ({snapshot.get('emp_code')}) "
        f"| State: {snapshot.get('state_code')}"
    )
    days_header = (
        f"Paid Days: {snapshot.get('paid_days')} / {snapshot.get('denominator_days')} "
        f"(LOP: {snapshot.get('lop_days')})"
    )
    lines_text.extend(
        [
            emp_header,
            f"Segment: {snapshot.get('segment_start')} to {snapshot.get('segment_end')}",
            days_header,
            "------------------------------------------------------------------------",
            "COMPONENT                               CATEGORY             AMOUNT (INR)",
            "------------------------------------------------------------------------",
        ]
    )

    for ln in snapshot.get("lines", []):
        name = str(ln.get("name", ln.get("code", "")))[:38].ljust(38)
        cat = str(ln.get("category", ""))[:18].ljust(18)
        amt = str(ln.get("amount", "0.00")).rjust(14)
        lines_text.append(f"{name}  {cat}  {amt}")

    gross_footer = (
        f"GROSS PAY: INR {snapshot.get('gross_pay')}   |   "
        f"TOTAL DEDUCTIONS: INR {snapshot.get('total_deductions')}"
    )
    regime_str = str(snapshot.get("tax_regime", "new")).upper()
    net_footer = f"NET TAKE-HOME PAY: INR {snapshot.get('net_pay')}   (Tax Regime: {regime_str})"
    lines_text.extend(
        [
            "------------------------------------------------------------------------",
            gross_footer,
            net_footer,
            "System-generated payslip by KaryaHR.",
        ]
    )

    stream_cmds = ["BT", "/F1 10 Tf", "40 780 Td", "14 TL"]
    for idx, row in enumerate(lines_text[:45]):
        escaped = _pdf_escape(row)
        if idx == 0:
            stream_cmds.append(f"({escaped}) Tj")
        else:
            stream_cmds.append(f"T* ({escaped}) Tj")
    stream_cmds.append("ET")
    stream_bytes = "\n".join(stream_cmds).encode("ascii")

    objects: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Courier >> endobj\n",
        f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("ascii")
        + stream_bytes
        + b"\nendstream endobj\n",
    ]

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)

    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return out.getvalue()


def _derive_password_fernet(user_password: str) -> Fernet:
    digest = hashlib.sha256(f"karyahr-payslip:{user_password}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_payslip_pdf(pdf_bytes: bytes, *, user_password: str | None) -> str:
    """Double-encrypt PDF bytes (employee password layer + platform envelope encryption)."""
    b64_pdf = base64.b64encode(pdf_bytes).decode("ascii")
    if user_password:
        pw_locked = _derive_password_fernet(user_password).encrypt(b64_pdf.encode("ascii")).decode("ascii")
        return encrypt_secret(f"PWLOCKED:{pw_locked}")
    return encrypt_secret(f"OPEN:{b64_pdf}")


def decrypt_payslip_pdf(encrypted_blob: str, *, supplied_password: str | None) -> bytes:
    """Unwrap envelope encryption and verify employee password when PDF password lock is active."""
    unwrapped = decrypt_secret(encrypted_blob)
    if unwrapped.startswith("OPEN:"):
        return base64.b64decode(unwrapped[5:].encode("ascii"))
    if unwrapped.startswith("PWLOCKED:"):
        if not supplied_password:
            raise ForbiddenError(
                f"This payslip PDF is password-protected. Hint: {PAYSLIP_UNLOCK_FORMULA_TEXT}",
                code="PAYSLIP_PASSWORD_REQUIRED",
            )
        try:
            b64_plain = (
                _derive_password_fernet(supplied_password.strip())
                .decrypt(unwrapped[9:].encode("ascii"))
                .decode("ascii")
            )
        except Exception as exc:
            raise ForbiddenError(
                "Incorrect payslip password. Check the password formula hint.",
                code="INVALID_PAYSLIP_PASSWORD",
            ) from exc
        return base64.b64decode(b64_plain.encode("ascii"))
    raise ValidationError("Corrupted payslip encryption envelope.")
