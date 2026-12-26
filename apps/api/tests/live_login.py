"""Shared live-API login helper that completes MFA when a demo secret is configured."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import httpx
import pyotp

DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
DEMO_MFA_SECRET = os.environ.get("UAT_DEMO_MFA_SECRET", "")
TENANT_SLUG = "acme-india"
_STEP_FILE = Path("/tmp/karyahr-live-totp-steps.json")


def _secret_key(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _load_steps() -> dict[str, int]:
    if not _STEP_FILE.exists():
        return {}
    try:
        raw = json.loads(_STEP_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): int(value) for key, value in raw.items()}


def fresh_totp_code(secret: str) -> str:
    """Return a TOTP code for a timestep that has not already been consumed."""
    key = _secret_key(secret)
    steps = _load_steps()
    last = steps.get(key, -1)
    step = int(time.time()) // 30
    if step <= last:
        time.sleep(max(0.0, (last + 1) * 30 - time.time()) + 0.5)
        step = int(time.time()) // 30
    steps[key] = step
    _STEP_FILE.write_text(json.dumps(steps), encoding="utf-8")
    return pyotp.TOTP(secret).at(step * 30)


def _verify_mfa(client: httpx.Client, challenge: str, secret: str) -> httpx.Response:
    verify = client.post(
        "/api/v1/auth/mfa/verify",
        json={"mfa_challenge_token": challenge, "code": fresh_totp_code(secret)},
    )
    if verify.status_code == 401 and "INVALID_MFA_CODE" in verify.text:
        time.sleep(max(0.0, 30 - (time.time() % 30)) + 0.5)
        verify = client.post(
            "/api/v1/auth/mfa/verify",
            json={"mfa_challenge_token": challenge, "code": fresh_totp_code(secret)},
        )
    return verify


def login_access_token(client: httpx.Client, email: str, *, tenant_slug: str = TENANT_SLUG) -> str:
    if not DEMO_PASSWORD:
        raise AssertionError("UAT_DEMO_CREDENTIAL must be set for live login tests.")
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": DEMO_PASSWORD, "tenant_slug": tenant_slug},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    if body["status"] == "authenticated":
        token = body["access_token"]
        assert token
        return str(token)
    if body["status"] in {"mfa_required", "mfa_enrollment_required"}:
        challenge = body["mfa_challenge_token"]
        enrolled_secret = DEMO_MFA_SECRET
        if body["status"] == "mfa_enrollment_required":
            setup = client.post(
                "/api/v1/auth/mfa/setup",
                params={"mfa_challenge_token": challenge},
            )
            assert setup.status_code == 200, setup.text
            enrolled_secret = setup.json()["secret"]
            confirm = client.post(
                "/api/v1/auth/mfa/confirm",
                params={"mfa_challenge_token": challenge},
                json={"code": fresh_totp_code(enrolled_secret)},
            )
            assert confirm.status_code == 200, confirm.text
            retry = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": DEMO_PASSWORD, "tenant_slug": tenant_slug},
            )
            assert retry.status_code == 200, retry.text
            body = retry.json()
            challenge = body["mfa_challenge_token"]
        if not enrolled_secret:
            raise AssertionError("UAT_DEMO_MFA_SECRET must be set when MFA is required.")
        verify = _verify_mfa(client, challenge, enrolled_secret)
        assert verify.status_code == 200, verify.text
        token = verify.json()["access_token"]
        assert token
        return str(token)
    raise AssertionError(body)
