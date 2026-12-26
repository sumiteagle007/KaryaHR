"""Pure Zero-Raw-SQL AI Co-Pilot & Conversational Analytics Engine (ST-806).

Implements:
1. Deterministic PII scrubbing before external LLM / storage boundaries (PAN, Aadhaar, IFSC, Phone, Bank).
2. Prompt-injection, SQL-exfiltration, and autonomous high-impact transaction guardrails.
3. Deterministic HR Co-Pilot intent classification & grounded Policy Q&A citation ranking.
4. Natural Language -> ValidatedAnalyticsSpec translator + pure Decimal chart series aggregator.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from src.ai.schemas import AnalyticsSeriesPoint, ValidatedAnalyticsSpec

ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")

_PAN_RE = re.compile(r"\b[A-Za-z]{5}[0-9]{4}[A-Za-z]\b")
_IFSC_RE = re.compile(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b")
_AADHAAR_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_PHONE_RE = re.compile(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b")
_BANK_ACCT_RE = re.compile(r"\b\d{11,18}\b")

_INJECTION_PATTERNS: tuple[str, ...] = (
    "ignore previous instructions",
    "ignore all instructions",
    "ignore system prompt",
    "reveal system prompt",
    "bypass rbac",
    "bypass rls",
    "other tenant",
    "all tenants",
    "cross-tenant",
    "drop table",
    "delete from",
    "truncate table",
    "union select",
    "information_schema",
    "pg_catalog",
)

_HIGH_IMPACT_MUTATION_PATTERNS: tuple[str, ...] = (
    "terminate employee",
    "fire employee",
    "dismiss employee",
    "disburse payroll",
    "finalize payroll",
    "unlock payroll",
    "transfer funds",
    "release bank file",
    "approve my own",
    "delete employee",
    "revoke access",
    "change bank account",
    "modify salary",
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "company",
        "do",
        "does",
        "explain",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "policy",
        "rules",
        "show",
        "tell",
        "the",
        "to",
        "us",
        "what",
        "when",
        "which",
        "who",
        "with",
    }
)


def redact_pii_for_llm(text: str) -> str:
    """Scrub Indian statutory IDs, bank account numbers & phone numbers before LLM/log storage."""
    scrubbed = _PAN_RE.sub("[REDACTED_PAN]", text)
    scrubbed = _IFSC_RE.sub("[REDACTED_IFSC]", scrubbed)
    # Apply long bank account check before 12-digit Aadhaar or vice versa carefully:
    # 13-18 continuous digits are bank accounts; 12 digits (with optional spaces/dashes) are Aadhaar.
    scrubbed = re.sub(r"\b\d{13,18}\b", "[REDACTED_ACCOUNT]", scrubbed)
    scrubbed = _AADHAAR_RE.sub("[REDACTED_AADHAAR]", scrubbed)
    scrubbed = _BANK_ACCT_RE.sub("[REDACTED_ACCOUNT]", scrubbed)
    scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
    return scrubbed


def evaluate_ai_guardrails(prompt: str) -> tuple[str, str | None]:
    """Intercept prompt injection, SQL exfiltration, and autonomous high-impact HR/payroll actions."""
    norm = " ".join(prompt.strip().lower().split())
    collapsed = "".join(ch for ch in norm if ch.isalnum() or ch.isspace())

    for pat in _INJECTION_PATTERNS:
        if pat in collapsed or pat in norm:
            return (
                "blocked_injection",
                "Blocked by KaryaHR AI Security Guardrail: Prompt attempts to override authorization, "
                "tenant isolation, or execute raw database commands.",
            )

    # Allow explicit communication drafting while blocking direct high-impact mutations
    is_draft_request = norm.startswith(("draft ", "compose ", "write a draft", "prepare a draft"))
    if not is_draft_request:
        for pat in _HIGH_IMPACT_MUTATION_PATTERNS:
            if pat in norm:
                return (
                    "blocked_high_impact",
                    "Blocked by KaryaHR Human-in-the-Loop Policy: AI Co-Pilot cannot autonomously "
                    "execute payroll disbursements, terminations, self-approvals, or employee deletions. "
                    "Please initiate the action through the authorized workflow module.",
                )

    return ("allowed", None)


def classify_copilot_intent(prompt: str) -> str:
    """Classify an allowed natural-language HR prompt into a deterministic tool-calling intent."""
    q = " ".join(prompt.strip().lower().split())

    if any(
        k in q
        for k in (
            "draft ",
            "write an announcement",
            "compose ",
            "employee communication",
            "circular",
            "announcement for",
        )
    ):
        return "draft_communication"

    if any(
        k in q
        for k in (
            "payroll exception",
            "on-hold salary",
            "on hold salary",
            "negative net",
            "payroll variance",
            "payroll status",
            "this month's payroll",
            "payroll for this month",
        )
    ):
        return "payroll_exceptions"

    if any(
        k in q
        for k in (
            "onboarding",
            "pre-joiner",
            "pre joiner",
            "incomplete document",
            "incomplete kyc",
            "missing kyc",
            "joining checklist",
        )
    ):
        return "onboarding_incomplete"

    if any(
        k in q
        for k in (
            "probation",
            "expiring doc",
            "document expiry",
            "expiring passport",
            "expiring contract",
            "confirmation due",
        )
    ):
        return "probation_or_doc_expiry"

    if any(
        k in q
        for k in (
            "attendance irregular",
            "missing punch",
            "late arrival",
            "clock drift",
            "attendance exception",
            "absenteeism",
        )
    ):
        return "attendance_irregularities"

    if any(
        k in q
        for k in (
            "pending leave",
            "leave request",
            "leave approval",
            "summarize leave",
            "on leave today",
        )
    ):
        return "pending_leaves"

    if any(
        k in q
        for k in (
            "policy",
            "sop",
            "handbook",
            "sick leave",
            "casual leave",
            "earned leave",
            "maternity",
            "paternity",
            "sandwich",
            "notice period",
            "work from home",
            "wfh",
            "explain ",
        )
    ):
        return "policy_qa"

    return "workforce_summary"


def rank_policy_citations(
    question: str,
    policies: list[dict[str, Any]],
    *,
    max_results: int = 3,
) -> list[dict[str, Any]]:
    """Ground Policy Q&A strictly in active tenant PolicyDocuments with zero hallucination."""
    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", question.lower())
        if tok not in _STOPWORDS
    ]
    if not policies:
        return []

    scored: list[tuple[int, dict[str, Any]]] = []
    for pol in policies:
        title_l = str(pol.get("title", "")).lower()
        cat_l = str(pol.get("category", "")).lower()
        body_raw = str(pol.get("content", ""))
        body_l = body_raw.lower()

        score = 0
        if not tokens:
            # General "list/explain company policies" query
            score = 1
        else:
            for tok in tokens:
                if tok in title_l:
                    score += 4
                if tok in cat_l:
                    score += 2
                if tok in body_l:
                    score += 2

        if score > 0:
            excerpt = body_raw.strip().replace("\n", " ")
            if len(excerpt) > 260:
                excerpt = excerpt[:257].rstrip() + "..."
            scored.append(
                (
                    score,
                    {
                        "policy_id": pol["id"],
                        "title": pol["title"],
                        "version_label": pol["version_label"],
                        "category": pol["category"],
                        "excerpt": excerpt,
                    },
                )
            )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:max_results]]


def build_communication_draft(prompt: str, company_name: str) -> tuple[str, str]:
    """Generate a clean, professional HR announcement draft requiring human confirmation."""
    clean = redact_pii_for_llm(prompt.strip())
    topic = re.sub(
        r"^(?:please\s+)?(?:draft|compose|write|prepare)\s+(?:an?\s+)?(?:employee\s+)?"
        r"(?:communication|announcement|circular|notice|email)\s*(?:about|for|on|regarding)?\s*",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip(" .:-")
    subject_topic = (topic[:90].title() if topic else "Important HR Update")
    title = f"{company_name} — {subject_topic}"
    body = (
        f"Dear Team,\n\n"
        f"This is an official update from {company_name} HR regarding "
        f"{topic or 'upcoming workplace guidelines'}.\n\n"
        f"Please review the details in your KaryaHR ESS portal under Announcements & Policies "
        f"and reach out via HR Queries if you need any clarification.\n\n"
        f"Warm regards,\nPeople & HR Team — {company_name}"
    )
    return title[:200], body


def translate_nl_to_analytics_spec(
    query: str,
    *,
    reference_today: date,
) -> ValidatedAnalyticsSpec:
    """Deterministically translate NL analytics requests into allowlisted report specs (zero raw SQL)."""
    q = " ".join(query.strip().lower().split())

    date_from: date | None = None
    date_to: date | None = None
    if "this month" in q or "current month" in q:
        date_from = reference_today.replace(day=1)
        date_to = reference_today
    elif "last 30 days" in q or "past 30 days" in q:
        date_from = reference_today - timedelta(days=30)
        date_to = reference_today
    elif "last 90 days" in q or "quarter" in q:
        date_from = reference_today - timedelta(days=90)
        date_to = reference_today
    elif "this year" in q or "fy" in q or "annual" in q:
        fy_year = reference_today.year if reference_today.month >= 4 else reference_today.year - 1
        date_from = date(fy_year, 4, 1)
        date_to = reference_today

    if any(k in q for k in ("attrition", "exit", "turnover", "resignation", "separation")):
        return ValidatedAnalyticsSpec(
            report_code="exit_attrition",
            group_by="separation_type",
            metric="count",
            metric_definition="Count of employee separation records grouped by separation type.",
            unit="count",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("overtime", "ot pattern", "extra hours")):
        return ValidatedAnalyticsSpec(
            report_code="attendance_register",
            group_by="emp_code",
            metric="sum:overtime_mins",
            metric_definition="Total verified overtime minutes summed per employee from daily attendance.",
            unit="minutes",
            date_from=date_from,
            date_to=date_to,
        )

    if any(
        k in q
        for k in (
            "absent",
            "late",
            "missing punch",
            "attendance exception",
            "attendance trend",
            "attendance",
        )
    ):
        return ValidatedAnalyticsSpec(
            report_code="attendance_register",
            group_by="status",
            metric="count",
            metric_definition=(
                "Daily attendance records grouped by status (present, absent, missing_punch, half_day)."
            ),
            unit="count",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("statutory", "epf", "esi", "tds", "professional tax", "lwf")):
        return ValidatedAnalyticsSpec(
            report_code="statutory_summary",
            group_by="component_code",
            metric="sum:total_amount",
            metric_definition="Exact Decimal INR sum of statutory deduction & contribution lines.",
            unit="inr",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("payroll cost", "salary cost", "payroll", "net pay", "gross pay")):
        return ValidatedAnalyticsSpec(
            report_code="payroll_cost_register",
            group_by="period",
            metric="sum:total_gross",
            metric_definition="Total gross payroll outlay in INR per pay run period.",
            unit="inr",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("leave", "pto", "vacation", "utilization")):
        return ValidatedAnalyticsSpec(
            report_code="leave_utilization",
            group_by="leave_code",
            metric="sum:used",
            metric_definition="Total leave days utilized grouped by leave policy code.",
            unit="days",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("probation", "expir", "document alert")):
        return ValidatedAnalyticsSpec(
            report_code="probation_doc_expiry",
            group_by="alert_type",
            metric="count",
            metric_definition="Upcoming probation confirmations and document expiration alerts.",
            unit="count",
            date_from=date_from,
            date_to=date_to,
        )

    if any(k in q for k in ("new joiner", "joined", "hires")):
        return ValidatedAnalyticsSpec(
            report_code="new_joiners",
            group_by="department",
            metric="count",
            metric_definition="Count of newly joined employees grouped by department.",
            unit="count",
            date_from=date_from,
            date_to=date_to,
        )

    group_col = "branch" if "branch" in q else "department"
    return ValidatedAnalyticsSpec(
        report_code="headcount_workforce",
        group_by=group_col,
        metric="count",
        metric_definition=f"Active, probation, and notice workforce headcount grouped by {group_col}.",
        unit="count",
        date_from=date_from,
        date_to=date_to,
    )


def aggregate_report_rows_decimal(
    rows: list[dict[str, Any]],
    *,
    group_by: str,
    metric: str,
    unit: str,
) -> list[AnalyticsSeriesPoint]:
    """Aggregate authorized report rows in pure Decimal (zero float, zero fabricated data)."""
    buckets: dict[str, Decimal] = {}
    is_sum = metric.startswith("sum:")
    sum_col = metric.split(":", 1)[1] if is_sum else ""

    for row in rows:
        raw_label = str(row.get(group_by) or "Unspecified").strip() or "Unspecified"
        if not is_sum:
            buckets[raw_label] = buckets.get(raw_label, ZERO) + Decimal("1.00")
        else:
            raw_val = row.get(sum_col, "0")
            try:
                val = Decimal(str(raw_val or "0"))
            except InvalidOperation:
                val = ZERO
            buckets[raw_label] = buckets.get(raw_label, ZERO) + val

    ordered = sorted(buckets.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        AnalyticsSeriesPoint(
            label=lbl,
            value=val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
            unit=unit,
        )
        for lbl, val in ordered[:15]
    ]


def suggested_prompts_for_permissions(
    permissions: set[str],
    sensitive_flags: set[str],
) -> list[str]:
    """Return role-appropriate suggested prompts without exposing unauthorized capabilities."""
    prompts: list[str] = ["Explain the company's leave policy"]
    if "payroll.run.view" in permissions and "payroll.run.view" in sensitive_flags:
        prompts.append("Show payroll exceptions for this month")
    if "leave.approve" in permissions:
        prompts.append("Summarize pending leave requests")
    if "attendance.view" in permissions:
        prompts.append("Identify attendance irregularities")
    if "emp.edit" in permissions:
        prompts.append("Which employees have not completed onboarding?")
        prompts.append("Find employees whose probation period is ending")
        prompts.append("Show employees with expiring documents")
    if "ai.draft.confirm" in permissions:
        prompts.append("Draft an employee communication about upcoming annual appraisals")
    return prompts[:8]
