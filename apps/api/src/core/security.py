"""Password hashing (Argon2id), JWT tokens, TOTP MFA, and envelope encryption."""

from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet

from src.core.config import settings
from src.core.exceptions import UnauthorizedError

_password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def _get_fernet() -> Fernet:
    raw = settings.envelope_encryption_key.strip()
    try:
        decoded = base64.urlsafe_b64decode(raw.encode("utf-8"))
        if len(decoded) == 32:
            key = raw.encode("utf-8") if raw.endswith("=") or len(raw) == 44 else base64.urlsafe_b64encode(decoded)
            return Fernet(key)
    except (ValueError, TypeError):
        pass
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    """Encrypt sensitive application secrets (MFA seeds, PAN, bank account)."""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt sensitive application secrets."""
    return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")


def generate_mfa_secret() -> str:
    """Generate a Base32 TOTP secret for authenticator apps."""
    return pyotp.random_base32()


def get_totp_uri(secret: str, email: str) -> str:
    """Return otpauth:// provisioning URI for QR code enrollment."""
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="KaryaHR")


def verify_totp(secret: str, code: str) -> bool:
    """Verify a 6-digit TOTP code allowing 1 time-step clock skew."""
    return matching_totp_timestep(secret, code) is not None


def matching_totp_timestep(secret: str, code: str) -> int | None:
    """Return the matching TOTP timestep, or None when the code is invalid."""
    cleaned = code.strip().replace(" ", "")
    if not cleaned.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    now = int(datetime.now(UTC).timestamp())
    for offset in (-1, 0, 1):
        timestep = (now // 30) + offset
        if totp.at(timestep * 30) == cleaned:
            return timestep
    return None


def create_access_token(
    *,
    identity_id: uuid.UUID,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    auth_version: int,
    support_grant_id: uuid.UUID | None = None,
    active_role: str | None = None,
    ttl_minutes: int | None = None,
) -> str:
    """Issue a short-lived tenant-scoped JWT carrying auth_version for <1s revocation."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=ttl_minutes or settings.access_token_ttl_minutes)
    payload: dict[str, Any] = {
        "sub": str(identity_id),
        "tid": str(tenant_id),
        "mid": str(membership_id),
        "av": auth_version,
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if support_grant_id is not None:
        payload["sgrant"] = str(support_grant_id)
    if active_role:
        payload["role"] = active_role
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_platform_access_token(
    *,
    identity_id: uuid.UUID,
    auth_version: int,
    ttl_minutes: int | None = None,
) -> str:
    """Issue a short-lived Platform Console JWT. It is not scoped to a customer workspace."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=ttl_minutes or settings.access_token_ttl_minutes)
    payload: dict[str, Any] = {
        "sub": str(identity_id),
        "av": auth_version,
        "type": "platform_access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_platform_refresh_token(
    *,
    identity_id: uuid.UUID,
    auth_version: int,
    jti: str,
) -> str:
    """Issue a rotating Platform Console refresh token."""
    now = datetime.now(UTC)
    exp = now + timedelta(days=settings.refresh_token_ttl_days)
    payload: dict[str, Any] = {
        "sub": str(identity_id),
        "av": auth_version,
        "type": "platform_refresh",
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(
    *,
    identity_id: uuid.UUID,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    auth_version: int,
    jti: str,
    active_role: str | None = None,
) -> str:
    """Issue a rotating refresh token tracked by jti in Redis."""
    now = datetime.now(UTC)
    exp = now + timedelta(days=settings.refresh_token_ttl_days)
    payload: dict[str, Any] = {
        "sub": str(identity_id),
        "tid": str(tenant_id),
        "mid": str(membership_id),
        "av": auth_version,
        "type": "refresh",
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if active_role:
        payload["role"] = active_role
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_mfa_challenge_token(
    *,
    identity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    active_role: str | None = None,
) -> str:
    """Issue a 5-minute single-purpose token to complete MFA verification."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=5)
    payload: dict[str, Any] = {
        "sub": str(identity_id),
        "tid": str(tenant_id) if tenant_id else None,
        "role": active_role,
        "type": "mfa_challenge",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str, *, expected_type: str) -> dict[str, Any]:
    """Decode and validate JWT signature, expiry, and token type."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Your session has expired or is invalid. Please sign in again.") from exc

    if payload.get("type") != expected_type:
        raise UnauthorizedError("Invalid token type.")
    return payload
