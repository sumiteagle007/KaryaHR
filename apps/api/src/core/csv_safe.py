"""Spreadsheet formula-injection guards for CSV and Excel exports."""

from __future__ import annotations

_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Prefix formula-like cells so spreadsheet apps treat them as text."""
    text = "" if value is None else str(value)
    if text[:1] in _DANGEROUS_PREFIXES:
        return "'" + text
    return text


def sanitize_csv_row(values: list[object]) -> list[str]:
    return [sanitize_csv_cell(value) for value in values]
