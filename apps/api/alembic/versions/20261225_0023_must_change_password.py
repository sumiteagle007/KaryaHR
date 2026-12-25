"""Require a password change on first sign-in when the flag is set.

Revision ID: 20261225_0023
Revises: 20261225_0022
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261225_0023"
down_revision: str | None = "20261225_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "identities",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("identities", "must_change_password")  # expand-and-contract: verified-unused
