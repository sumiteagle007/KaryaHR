"""Restore Company Owner when employee provisioning removed the last owner.

Revision ID: 20261225_0020
Revises: 20261225_0019
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261225_0020"
down_revision: str | None = "20261225_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
          rec RECORD;
        BEGIN
          FOR rec IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', rec.id::text, true);
            UPDATE user_role_assignments AS assignment
               SET deleted_at = NULL,
                   updated_at = NOW()
             WHERE assignment.id = (
               SELECT candidate.id
                 FROM user_role_assignments AS candidate
                 JOIN roles
                   ON roles.id = candidate.role_id
                  AND roles.tenant_id = candidate.tenant_id
                 JOIN tenant_memberships AS membership
                   ON membership.id = candidate.membership_id
                  AND membership.tenant_id = candidate.tenant_id
                WHERE candidate.tenant_id = rec.id
                  AND roles.code = 'company_owner'
                  AND roles.deleted_at IS NULL
                  AND candidate.deleted_at IS NOT NULL
                  AND membership.deleted_at IS NULL
                  AND membership.status = 'active'
                  AND NOT EXISTS (
                    SELECT 1
                      FROM user_role_assignments AS live
                      JOIN roles AS live_role
                        ON live_role.id = live.role_id
                       AND live_role.tenant_id = live.tenant_id
                     WHERE live.tenant_id = rec.id
                       AND live_role.code = 'company_owner'
                       AND live.deleted_at IS NULL
                  )
                ORDER BY candidate.deleted_at DESC
                LIMIT 1
             );
          END LOOP;
        END
        $$;
        """
    )


def downgrade() -> None:
    # Restored owner assignments stay in place; the previous removal was accidental.
    return
