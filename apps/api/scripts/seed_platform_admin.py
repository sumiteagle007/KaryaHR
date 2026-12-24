"""Seed a local KaryaHR Platform Owner for console verification.

This script is for local development only. It does not change UAT or production.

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

from src.core.database import get_session_factory
from src.core.security import encrypt_secret, hash_password
from src.identity.models import Identity

PLATFORM_EMAIL = os.environ.get("KARYAHR_PLATFORM_ADMIN_EMAIL", "platform@karyahr.in")
PLATFORM_NAME = "KaryaHR Platform Owner"
PLATFORM_MFA_SECRET = os.environ.get("KARYAHR_PLATFORM_ADMIN_MFA_SECRET", "KARYAHRPLATFORMADMINMFASECRET")


def _password() -> str:
    return os.environ.get(
        "KARYAHR_PLATFORM_ADMIN_PASSWORD",
        os.environ.get("UAT_DEMO_CREDENTIAL", "KaryaUAT#2026"),
    )


async def seed() -> None:
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            identity = (
                await session.execute(select(Identity).where(Identity.email == PLATFORM_EMAIL))
            ).scalar_one_or_none()
            if identity is None:
                identity = Identity(
                    email=PLATFORM_EMAIL,
                    full_name=PLATFORM_NAME,
                    password_hash=hash_password(_password()),
                    is_platform_admin=True,
                    mfa_enabled=True,
                    mfa_secret_enc=encrypt_secret(PLATFORM_MFA_SECRET),
                    status="active",
                )
                session.add(identity)
            else:
                identity.full_name = PLATFORM_NAME
                identity.password_hash = hash_password(_password())
                identity.is_platform_admin = True
                identity.mfa_enabled = True
                identity.mfa_secret_enc = encrypt_secret(PLATFORM_MFA_SECRET)
                identity.status = "active"
                identity.deleted_at = None
    print(f"Platform owner ready: {PLATFORM_EMAIL}")


if __name__ == "__main__":
    asyncio.run(seed())
