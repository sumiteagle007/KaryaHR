"""Shared live-API login helper that completes MFA when a demo secret is configured."""

from __future__ import annotations

import os

import httpx
import pyotp

DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
DEMO_MFA_SECRET = os.environ.get("UAT_DEMO_MFA_SECRET", "")
TENANT_SLUG = "acme-india"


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
                json={"code": pyotp.TOTP(enrolled_secret).now()},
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
        verify = client.post(
            "/api/v1/auth/mfa/verify",
            json={"mfa_challenge_token": challenge, "code": pyotp.TOTP(enrolled_secret).now()},
        )
        assert verify.status_code == 200, verify.text
        token = verify.json()["access_token"]
        assert token
        return str(token)
    raise AssertionError(body)
