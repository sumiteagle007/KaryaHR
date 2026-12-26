"""Quarterly Form 24Q (Annexure-I / FVU) & Annual Form 16 Part B Engine (REQ-PAY-007, ST-606).

Consumes normalized `payroll_item_lines`, `payroll_ytd_imports`, `tax_declarations`, and
effective-dated `StatutoryRuleVersion` records with 100% Python `Decimal` precision.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from src.core.csv_safe import sanitize_csv_cell
from src.core.exceptions import ValidationError
from src.payroll.exports import build_payslip_pdf_bytes
from src.payroll.statutory import RuleRecord, calculate_monthly_tds, resolve_effective_rule

ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")
TAN_REGEX = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")
PAN_REGEX = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def validate_indian_tan(tan: str | None) -> str:
    """Validate 10-character Indian Tax Deduction Account Number (AAAA99999A)."""
    cleaned = (tan or "").strip().upper()
    if not TAN_REGEX.match(cleaned):
        raise ValidationError(
            "Valid 10-character Employer TAN (e.g. MUMK12345A) is required for Form 24Q / Form 16.",
            code="INVALID_EMPLOYER_TAN",
        )
    return cleaned


def normalize_employee_pan_for_traces(pan_plain: str | None) -> tuple[str, str]:
    """Return (traces_pan, remark_code) using 'PANNOTAVBL' + code 'C' (Sec 206AA) when invalid."""
    cleaned = (pan_plain or "").strip().upper()
    if PAN_REGEX.match(cleaned):
        return cleaned, "N"  # Normal deduction
    return "PANNOTAVBL", "C"  # Higher rate u/s 206AA due to missing/invalid PAN


def resolve_indian_fy_quarter_months(
    financial_year: str,
    quarter: str,
) -> list[tuple[int, int]]:
    """Map ('2026-27', 'Q1'..'Q4') to ordered [(pay_year, pay_month), ...] tuples."""
    parts = financial_year.strip().split("-")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit() and len(parts[0]) == 4):
        raise ValidationError(f"Invalid financial_year '{financial_year}'; expected 'YYYY-YY'.")
    start_year = int(parts[0])
    if int(parts[1]) != (start_year + 1) % 100:
        raise ValidationError(f"Mismatched financial_year '{financial_year}'.")

    q = quarter.strip().upper()
    if q == "Q1":
        return [(start_year, 4), (start_year, 5), (start_year, 6)]
    if q == "Q2":
        return [(start_year, 7), (start_year, 8), (start_year, 9)]
    if q == "Q3":
        return [(start_year, 10), (start_year, 11), (start_year, 12)]
    if q == "Q4":
        return [(start_year + 1, 1), (start_year + 1, 2), (start_year + 1, 3)]
    raise ValidationError("Quarter must be one of Q1, Q2, Q3, or Q4.")


def resolve_full_fy_months(financial_year: str) -> list[tuple[int, int]]:
    """Return all 12 (pay_year, pay_month) tuples for an Indian financial year (Apr..Mar)."""
    months: list[tuple[int, int]] = []
    for q in ("Q1", "Q2", "Q3", "Q4"):
        months.extend(resolve_indian_fy_quarter_months(financial_year, q))
    return months


# ---------------------------------------------------------------------------
# 1. Quarterly Form 24Q (Annexure-I CSV & NSDL e-TDS `^`-delimited Batch Text)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Form24QDeducteeRow:
    pay_year: int
    pay_month: int
    payment_date: date
    emp_code: str
    emp_name: str
    pan_plain: str | None
    taxable_amount_paid: Decimal
    tds_deducted: Decimal


@dataclass(frozen=True)
class Form24QExportBundle:
    financial_year: str
    quarter: str
    employer_tan: str
    challan_count: int
    deductee_row_count: int
    total_taxable_paid: Decimal
    total_tds_deposited: Decimal
    annexure_csv: str
    fvu_batch_txt: str


def generate_form_24q_bundle(
    *,
    financial_year: str,
    quarter: str,
    employer_name: str,
    employer_tan: str | None,
    employer_pan: str | None,
    rows: list[Form24QDeducteeRow],
) -> Form24QExportBundle:
    """Build CA-reconciled Form 24Q Annexure-I CSV and NSDL `^`-delimited FVU batch text."""
    valid_tan = validate_indian_tan(employer_tan)
    allowed_months = set(resolve_indian_fy_quarter_months(financial_year, quarter))
    clean_emp_pan = (employer_pan or "PANNOTAVBL").strip().upper()

    filtered = [
        r
        for r in rows
        if (r.pay_year, r.pay_month) in allowed_months
        and (r.taxable_amount_paid > ZERO or r.tds_deducted > ZERO)
    ]
    filtered.sort(key=lambda r: (r.pay_year, r.pay_month, r.emp_code))

    # Build Annexure-I CSV
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, lineterminator="\n")
    writer.writerow(
        [
            "Financial_Year",
            "Quarter",
            "Pay_Period",
            "Section_Code",
            "Emp_Code",
            "Employee_PAN",
            "Employee_Name",
            "Payment_Date",
            "Taxable_Amount_Paid",
            "Income_Tax_TDS",
            "Education_Cess",
            "Total_TDS_Deposited",
            "Remark_Code",
        ]
    )

    by_month: dict[tuple[int, int], list[Form24QDeducteeRow]] = {}
    total_paid = ZERO
    total_tds = ZERO

    for r in filtered:
        traces_pan, remark_code = normalize_employee_pan_for_traces(r.pan_plain)
        # Split total TDS into base income tax + 4% cess component for 24Q reporting
        total_row_tds = r.tds_deducted.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        base_tax = (total_row_tds / Decimal("1.04")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        cess_part = max(ZERO, total_row_tds - base_tax)

        writer.writerow(
            [
                financial_year,
                quarter.upper(),
                f"{r.pay_year}-{r.pay_month:02d}",
                "92B",
                r.emp_code,
                traces_pan,
                sanitize_csv_cell(r.emp_name.strip()),
                r.payment_date.isoformat(),
                f"{r.taxable_amount_paid:.2f}",
                f"{base_tax:.2f}",
                f"{cess_part:.2f}",
                f"{total_row_tds:.2f}",
                remark_code,
            ]
        )
        by_month.setdefault((r.pay_year, r.pay_month), []).append(r)
        total_paid += r.taxable_amount_paid
        total_tds += total_row_tds

    # Build NSDL e-TDS `^`-delimited Batch Text (FH -> BH -> CD -> DD)
    fy_compact = financial_year.replace("-", "")
    challan_cnt = len(by_month)
    fvu_lines: list[str] = [
        f"1^FH^NS1^R^{date.today().strftime('%d%m%Y')}^1^D^{valid_tan}^1",
        (
            f"2^BH^1^{challan_cnt}^24Q^^^{valid_tan}^^{clean_emp_pan}^"
            f"{fy_compact}^{quarter.upper()}^{employer_name.strip()[:75]}^"
            f"{total_tds:.2f}"
        ),
    ]
    line_no = 3
    for cd_idx, ((yr, mo), m_rows) in enumerate(sorted(by_month.items()), start=1):
        challan_tds = sum(
            (mr.tds_deducted.quantize(TWO_PLACES, rounding=ROUND_HALF_UP) for mr in m_rows), ZERO
        )
        fvu_lines.append(
            f"{line_no}^CD^1^{cd_idx}^{len(m_rows)}^N^^^{challan_tds:.2f}^{yr}{mo:02d}^92B"
        )
        line_no += 1
        for dd_idx, mr in enumerate(m_rows, start=1):
            t_pan, rem_code = normalize_employee_pan_for_traces(mr.pan_plain)
            m_tds = mr.tds_deducted.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            fvu_lines.append(
                f"{line_no}^DD^1^{cd_idx}^{dd_idx}^O^{t_pan}^{mr.emp_name.strip()[:75]}^"
                f"{mr.payment_date.strftime('%d%m%Y')}^{mr.taxable_amount_paid:.2f}^"
                f"{m_tds:.2f}^{rem_code}"
            )
            line_no += 1

    return Form24QExportBundle(
        financial_year=financial_year,
        quarter=quarter.upper(),
        employer_tan=valid_tan,
        challan_count=challan_cnt,
        deductee_row_count=len(filtered),
        total_taxable_paid=total_paid.quantize(TWO_PLACES),
        total_tds_deposited=total_tds.quantize(TWO_PLACES),
        annexure_csv=csv_buf.getvalue(),
        fvu_batch_txt="\n".join(fvu_lines) + "\n",
    )


# ---------------------------------------------------------------------------
# 2. Annual Form 16 Part B Computation & PDF-1.4 Certificate Generator
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Form16PartBSummary:
    financial_year: str
    assessment_year: str
    employer_name: str
    employer_tan: str
    employer_pan: str
    emp_code: str
    emp_name: str
    employee_pan: str
    regime: str
    gross_salary_17_1: Decimal
    prev_employer_income: Decimal
    exempt_allowances_sec10: Decimal
    standard_deduction_16ia: Decimal
    professional_tax_16iii: Decimal
    income_chargeable_salaries: Decimal
    chapter_via_deductions: Decimal
    net_taxable_income: Decimal
    tax_on_total_income: Decimal
    rebate_87a: Decimal
    surcharge: Decimal
    health_education_cess: Decimal
    total_tax_payable: Decimal
    total_tds_deducted: Decimal
    net_tax_payable_or_refund: Decimal


def compute_assessment_year(financial_year: str) -> str:
    """Convert FY '2026-27' -> AY '2027-28'."""
    resolve_indian_fy_quarter_months(financial_year, "Q1")
    start_yr = int(financial_year.strip().split("-")[0])
    ay_start = start_yr + 1
    ay_end = str(ay_start + 1)[-2:]
    return f"{ay_start}-{ay_end}"


def compute_form16_part_b(
    *,
    financial_year: str,
    employer_name: str,
    employer_tan: str | None,
    employer_pan: str | None,
    emp_code: str,
    emp_name: str,
    employee_pan: str | None,
    regime: str,
    in_app_gross_earnings: Decimal,
    in_app_exempt_reimbursements: Decimal,
    in_app_pt_deducted: Decimal,
    in_app_tds_deducted: Decimal,
    ytd_opening_gross: Decimal,
    ytd_opening_pt: Decimal,
    ytd_opening_tds: Decimal,
    prev_employer_income: Decimal,
    prev_employer_tds: Decimal,
    verified_deductions_jsonb: dict[str, Any],
    rules: list[RuleRecord],
) -> Form16PartBSummary:
    """Compute audited Annual Form 16 Part B annexure figures using published FY TDS rules."""
    valid_tan = validate_indian_tan(employer_tan)
    ay = compute_assessment_year(financial_year)
    fy_start_yr = int(financial_year.strip().split("-")[0])
    fy_end_date = date(fy_start_yr + 1, 3, 31)

    tds_rule = resolve_effective_rule(
        rules,
        country_code="IN",
        rule_type="TDS",
        pay_period_start=fy_end_date,
        pay_period_end=fy_end_date,
    )
    assert tds_rule is not None

    traces_pan, _ = normalize_employee_pan_for_traces(employee_pan)
    has_valid_pan = traces_pan != "PANNOTAVBL"

    gross_17_1 = (in_app_gross_earnings + ytd_opening_gross).quantize(TWO_PLACES)
    hra_exempt = (
        Decimal(str(verified_deductions_jsonb.get("HRA_EXEMPT", "0")))
        if regime.lower() == "old"
        else ZERO
    )
    exempt_sec10 = (in_app_exempt_reimbursements + max(ZERO, hra_exempt)).quantize(TWO_PLACES)
    total_pt = (in_app_pt_deducted + ytd_opening_pt).quantize(TWO_PLACES)

    # Pass HRA-netted taxable gross into calculate_monthly_tds (with HRA_EXEMPT zeroed so not subtracted twice)
    ded_without_hra = {
        k: v for k, v in verified_deductions_jsonb.items() if str(k).upper() != "HRA_EXEMPT"
    }
    taxable_curr_emp = max(ZERO, gross_17_1 - exempt_sec10)

    tds_calc = calculate_monthly_tds(
        regime=regime,
        ytd_taxable_gross=taxable_curr_emp,
        prev_employer_income=prev_employer_income,
        current_month_taxable_gross=ZERO,
        projected_monthly_taxable_gross=ZERO,
        remaining_future_months=0,
        ytd_tds_deducted=ZERO,
        prev_employer_tds=ZERO,
        annual_pt_deduction=total_pt,
        deductions_jsonb=ded_without_hra,
        has_valid_pan=has_valid_pan,
        rules_jsonb=tds_rule.rules_jsonb,
    )

    pt_allowed = total_pt if regime.lower() == "old" else ZERO
    income_salaries = max(
        ZERO,
        gross_17_1 + prev_employer_income - exempt_sec10 - tds_calc.standard_deduction - pt_allowed,
    ).quantize(TWO_PLACES)
    chapter_via = max(ZERO, tds_calc.chapter_via_and_exemptions - pt_allowed).quantize(TWO_PLACES)
    total_tds = (in_app_tds_deducted + ytd_opening_tds + prev_employer_tds).quantize(TWO_PLACES)
    net_diff = (tds_calc.total_annual_tax - total_tds).quantize(TWO_PLACES)

    return Form16PartBSummary(
        financial_year=financial_year,
        assessment_year=ay,
        employer_name=employer_name,
        employer_tan=valid_tan,
        employer_pan=(employer_pan or "PANNOTAVBL").strip().upper(),
        emp_code=emp_code,
        emp_name=emp_name,
        employee_pan=traces_pan,
        regime=regime.lower(),
        gross_salary_17_1=gross_17_1,
        prev_employer_income=prev_employer_income.quantize(TWO_PLACES),
        exempt_allowances_sec10=exempt_sec10,
        standard_deduction_16ia=tds_calc.standard_deduction,
        professional_tax_16iii=pt_allowed,
        income_chargeable_salaries=income_salaries,
        chapter_via_deductions=chapter_via,
        net_taxable_income=tds_calc.net_taxable_income,
        tax_on_total_income=tds_calc.annual_slab_tax,
        rebate_87a=tds_calc.rebate_87a,
        surcharge=tds_calc.surcharge,
        health_education_cess=tds_calc.cess,
        total_tax_payable=tds_calc.total_annual_tax,
        total_tds_deducted=total_tds,
        net_tax_payable_or_refund=net_diff,
    )


def build_form16_part_b_pdf_bytes(summary: Form16PartBSummary) -> bytes:
    """Render an official-structured PDF-1.4 Form 16 Part B certificate annexure."""
    pseudo_snapshot: dict[str, Any] = {
        "watermark": f"FORM 16 PART B | FY {summary.financial_year} (AY {summary.assessment_year})",
        "pay_year": int(summary.financial_year.split("-")[0]) + 1,
        "pay_month": 3,
        "emp_name": f"{summary.emp_name} (PAN: {summary.employee_pan})",
        "emp_code": summary.emp_code,
        "state_code": f"TAN:{summary.employer_tan}",
        "segment_start": f"{summary.financial_year.split('-')[0]}-04-01",
        "segment_end": f"{int(summary.financial_year.split('-')[0]) + 1}-03-31",
        "paid_days": "365",
        "lop_days": "0",
        "denominator_days": "365",
        "gross_pay": str(summary.gross_salary_17_1 + summary.prev_employer_income),
        "total_deductions": str(summary.total_tds_deducted),
        "net_pay": str(summary.net_tax_payable_or_refund),
        "tax_regime": summary.regime,
        "lines": [
            {
                "name": "1. Gross Salary u/s 17(1)",
                "category": "Sec 17(1)",
                "amount": str(summary.gross_salary_17_1),
            },
            {
                "name": "2. Prev Employer Salary (12B)",
                "category": "Form 12B",
                "amount": str(summary.prev_employer_income),
            },
            {
                "name": "3. Less: Exempt u/s 10",
                "category": "Sec 10",
                "amount": str(summary.exempt_allowances_sec10),
            },
            {
                "name": "4. Less: Std Deduction 16(ia)",
                "category": "Sec 16(ia)",
                "amount": str(summary.standard_deduction_16ia),
            },
            {
                "name": "5. Less: Prof Tax 16(iii)",
                "category": "Sec 16(iii)",
                "amount": str(summary.professional_tax_16iii),
            },
            {
                "name": "6. Chargeable Head Salaries",
                "category": "Subtotal",
                "amount": str(summary.income_chargeable_salaries),
            },
            {
                "name": "7. Less: Chapter VI-A Ded",
                "category": "Ch VI-A",
                "amount": str(summary.chapter_via_deductions),
            },
            {
                "name": "8. Net Taxable Income",
                "category": "Taxable",
                "amount": str(summary.net_taxable_income),
            },
            {
                "name": "9. Tax on Total Income",
                "category": "Slab Tax",
                "amount": str(summary.tax_on_total_income),
            },
            {
                "name": "10. Less: Rebate u/s 87A",
                "category": "Sec 87A",
                "amount": str(summary.rebate_87a),
            },
            {
                "name": "11. Surcharge + 4% Cess",
                "category": "Cess",
                "amount": str(summary.surcharge + summary.health_education_cess),
            },
            {
                "name": "12. Total Tax Payable",
                "category": "Tax Due",
                "amount": str(summary.total_tax_payable),
            },
            {
                "name": "13. Less: Total TDS Deducted",
                "category": "TDS Paid",
                "amount": str(summary.total_tds_deducted),
            },
        ],
    }
    return build_payslip_pdf_bytes(pseudo_snapshot, company_name=summary.employer_name)
