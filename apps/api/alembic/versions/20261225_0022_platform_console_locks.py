"""Platform Console access locks, deletion retention, and platform audit.

Revision ID: 20261225_0022
Revises: 20261225_0021
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261225_0022"
down_revision: str | None = "20261225_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_access_locks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("lock_scope", sa.String(32), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("identity_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("identities.id"), nullable=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "locked_by_identity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identities.id"),
            nullable=False,
        ),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("unlocked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "unlocked_by_identity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identities.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_platform_access_locks_tenant_scope",
        "platform_access_locks",
        ["tenant_id", "lock_scope"],
    )
    op.create_index(
        "uq_platform_access_locks_active_workspace",
        "platform_access_locks",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("lock_scope = 'workspace' AND unlocked_at IS NULL"),
    )
    op.create_index(
        "uq_platform_access_locks_active_member",
        "platform_access_locks",
        ["tenant_id", "membership_id", "lock_scope"],
        unique=True,
        postgresql_where=sa.text("membership_id IS NOT NULL AND unlocked_at IS NULL"),
    )

    op.create_table(
        "platform_workspace_deletions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "requested_by_identity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identities.id"),
            nullable=False,
        ),
        sa.Column("confirmation_slug", sa.String(100), nullable=False),
        sa.Column("export_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'pending_retention'"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "platform_audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "actor_identity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identities.id"),
            nullable=True,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity_type", sa.String(100), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("before_jsonb", postgresql.JSONB(), nullable=True),
        sa.Column("after_jsonb", postgresql.JSONB(), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
    )
    op.create_index(
        "ix_platform_audit_logs_created_at",
        "platform_audit_logs",
        ["created_at"],
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'karyahr_app') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE platform_access_locks TO karyahr_app;
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE platform_workspace_deletions TO karyahr_app;
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE platform_audit_logs TO karyahr_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.drop_index("ix_platform_audit_logs_created_at", table_name="platform_audit_logs")
    op.drop_table("platform_audit_logs")
    op.drop_table("platform_workspace_deletions")
    op.drop_index("uq_platform_access_locks_active_member", table_name="platform_access_locks")
    op.drop_index("uq_platform_access_locks_active_workspace", table_name="platform_access_locks")
    op.drop_index("ix_platform_access_locks_tenant_scope", table_name="platform_access_locks")
    op.drop_table("platform_access_locks")
