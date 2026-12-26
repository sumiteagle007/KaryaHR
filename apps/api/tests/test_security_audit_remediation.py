"""Unit tests for KaryaHR security-audit remediations."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from src.core.csv_safe import sanitize_csv_cell
from src.core.exceptions import ValidationError
from src.core.kyc_vault import encrypt_kyc_payload, mask_kyc_payload
from src.core.passwords import assert_new_password_policy
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES, WORKSPACE_ROLE_ASSIGNERS, DataScope
from src.main import app


def test_csv_formula_prefix_is_neutralized() -> None:
    assert sanitize_csv_cell("=CMD()") == "'=CMD()"
    assert sanitize_csv_cell("+1+1") == "'+1+1"
    assert sanitize_csv_cell("Priya") == "Priya"


def test_new_password_policy_requires_length_and_complexity() -> None:
    with pytest.raises(ValidationError):
        assert_new_password_policy("short")
    with pytest.raises(ValidationError):
        assert_new_password_policy("alllowercase1")
    assert_new_password_policy("KaryaSafe#2026")


def test_kyc_payload_is_encrypted_and_masked() -> None:
    sealed = encrypt_kyc_payload({"pan": "ABCDE1234F", "phone": "9876543210"})
    assert sealed["pan"].startswith("enc:")
    assert "ABCDE1234F" not in sealed["pan"]
    masked = mask_kyc_payload(sealed)
    assert masked["pan"].endswith("234F")
    assert "ABCDE" not in masked["pan"]


def test_department_head_cannot_assign_workspace_roles() -> None:
    assert "dept_head" not in WORKSPACE_ROLE_ASSIGNERS
    dept = next(t for t in DEFAULT_ROLE_TEMPLATES if t.code == "dept_head")
    assert dept.default_scope == DataScope.DEPT


def test_security_headers_and_generic_errors() -> None:
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert health.headers["X-Frame-Options"] == "DENY"
    assert health.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert "default-src" in health.headers["Content-Security-Policy"]


def _pin_staging_public_host(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.config import settings

    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "public_app_url", "https://uat.spekkatech.com")
    monkeypatch.setattr(settings, "allowed_hosts", [])


def test_staging_keeps_public_host_pinning(monkeypatch: pytest.MonkeyPatch) -> None:
    _pin_staging_public_host(monkeypatch)
    client = TestClient(app)
    allowed = client.get("/health", headers={"Host": "uat.spekkatech.com"})
    rejected = client.get("/health", headers={"Host": "evil.example"})
    loopback_from_public_client = client.get("/health", headers={"Host": "127.0.0.1"})
    assert allowed.status_code == 200
    assert rejected.status_code == 400
    assert loopback_from_public_client.status_code == 400


def test_staging_allows_loopback_container_healthcheck(monkeypatch: pytest.MonkeyPatch) -> None:
    _pin_staging_public_host(monkeypatch)
    client = TestClient(app, client=("127.0.0.1", 50000))
    health = client.get("/health", headers={"Host": "127.0.0.1"})
    other = client.get("/api/v1/auth/me", headers={"Host": "127.0.0.1"})
    public_health = client.get("/health", headers={"Host": "uat.spekkatech.com"})
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert other.status_code == 400
    assert public_health.status_code == 200


def test_staging_rejects_weak_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.config import Settings

    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("JWT_SECRET_KEY", "uat-change-me-random-64-byte-jwt-signing-secret-key-2026")
    monkeypatch.setenv("ENVELOPE_ENCRYPTION_KEY", "a" * 32)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://karyahr_app:not-the-default@localhost:5432/karyahr",
    )
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings()


def test_openapi_uses_post_kyc_portal() -> None:
    client = TestClient(app)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/onboarding/public/pre-joiners/{pre_joiner_id}/portal" in paths
    assert "post" in paths["/api/v1/onboarding/public/pre-joiners/{pre_joiner_id}/portal"]
    assert "/api/v1/integrations/public/sso/callback" in paths


def test_seed_scripts_require_environment_credentials() -> None:
    seed_path = os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_uat_demo.py")
    seed = open(seed_path, encoding="utf-8").read()
    platform = open(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_platform_admin.py"),
        encoding="utf-8",
    ).read()
    assert "UAT_DEMO_CREDENTIAL" in seed
    assert "KaryaUAT#" not in seed
    assert "KARYAHR_PLATFORM_ADMIN_PASSWORD" in platform
    assert "KARYAHRPLATFORMADMINMFASECRET" not in platform


def test_web_middleware_sets_nonce_csp() -> None:
    middleware = open(
        os.path.join(os.path.dirname(__file__), "..", "..", "web", "src", "middleware.ts"),
        encoding="utf-8",
    ).read()
    caddy = open(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "infra", "docker", "Caddyfile.uat"),
        encoding="utf-8",
    ).read()
    assert "nonce-" in middleware
    assert "strict-dynamic" in middleware
    assert "script-src 'self';" not in caddy
