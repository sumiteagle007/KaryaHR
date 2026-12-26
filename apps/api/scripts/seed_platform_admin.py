"""Seed a local KaryaHR Platform Owner for console verification.

This script is for local development only. It does not change UAT or production.
Credentials must come from the environment; there are no committed defaults.

Usage:
    uv run python scripts/seed_platform_admin.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from src.core.database import activate_auth_bootstrap, get_session_factory
from src.core.security import encrypt_secret, hash_password
from src.identity.models import Identity

PLATFORM_NAME = "KaryaHR Platform Owner"


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} must be set in the environment.")
    return value


async def seed() -> None:
    email = _require_env("KARYAHR_PLATFORM_ADMIN_EMAIL")
    password = _require_env("KARYAHR_PLATFORM_ADMIN_PASSWORD")
    mfa_secret = _require_env("KARYAHR_PLATFORM_ADMIN_MFA_SECRET")
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            await activate_auth_bootstrap(session)
            identity = (
                await session.execute(select(Identity).where(Identity.email == email))
            ).scalar_one_or_none()
            if identity is None:
                identity = Identity(
                    email=email,
                    full_name=PLATFORM_NAME,
                    password_hash=hash_password(password),
                    is_platform_admin=True,
                    mfa_enabled=True,
                    mfa_secret_enc=encrypt_secret(mfa_secret),
                    status="active",
                )
                session.add(identity)
            else:
                identity.full_name = PLATFORM_NAME
                identity.password_hash = hash_password(password)
                identity.is_platform_admin = True
                identity.mfa_enabled = True
                identity.mfa_secret_enc = encrypt_secret(mfa_secret)
                identity.status = "active"
                identity.deleted_at = None
    print(f"Platform owner ready: {email}")


if __name__ == "__main__":
    asyncio.run(seed())
