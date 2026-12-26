"""Encrypt and mask pre-joiner KYC fields stored in JSONB."""

from __future__ import annotations

from typing import Any

from src.core.security import decrypt_secret, encrypt_secret

SENSITIVE_KYC_FIELDS: tuple[str, ...] = (
    "pan",
    "aadhaar",
    "bank_account",
    "bank_ifsc",
    "uan",
    "esic_no",
    "phone",
)
_ENC_PREFIX = "enc:"


def encrypt_kyc_payload(submitted: dict[str, Any]) -> dict[str, Any]:
    sealed = dict(submitted)
    for field in SENSITIVE_KYC_FIELDS:
        raw = sealed.get(field)
        if raw is None:
            continue
        text = str(raw).strip()
        if not text or text.startswith(_ENC_PREFIX):
            continue
        sealed[field] = _ENC_PREFIX + encrypt_secret(text)
    return sealed


def decrypt_kyc_payload(submitted: dict[str, Any]) -> dict[str, Any]:
    opened = dict(submitted)
    for field in SENSITIVE_KYC_FIELDS:
        raw = opened.get(field)
        if not isinstance(raw, str) or not raw.startswith(_ENC_PREFIX):
            continue
        opened[field] = decrypt_secret(raw[len(_ENC_PREFIX) :])
    return opened


def mask_kyc_payload(submitted: dict[str, Any]) -> dict[str, Any]:
    opened = decrypt_kyc_payload(submitted)
    masked = dict(opened)
    for field in SENSITIVE_KYC_FIELDS:
        raw = masked.get(field)
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        masked[field] = ("*" * max(0, len(text) - 4)) + text[-4:]
    return masked
