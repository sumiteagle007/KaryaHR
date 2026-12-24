"""Give Department Head tenant-wide admin access without employee create.

Revision ID: 20261225_0019
Revises: 20261224_0018
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261225_0019"
down_revision: str | None = "20261224_0018"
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
            UPDATE roles
               SET permissions_jsonb = '["billing.view", "billing.edit", "billing.export", "support_access.view", "support_access.create", "support_access.edit", "support_access.delete", "statutory.view", "org.view", "org.create", "org.edit", "org.delete", "roles.view", "roles.create", "roles.edit", "roles.delete", "workflows.view", "workflows.create", "workflows.edit", "workflows.delete", "emp.view", "emp.edit", "emp.export", "emp.delete", "attendance.view", "attendance.create", "attendance.edit", "attendance.export", "leave.view", "leave.create", "leave.edit", "leave.export", "expense.view", "expense.create", "expense.edit", "exit.view", "exit.edit", "exit.export", "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.export", "performance.view", "performance.cycle.manage", "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm", "integrations.manage", "reports.view", "reports.export", "reports.custom.manage", "audit.view", "audit.export", "production.view", "production.create", "production.edit", "production.approve", "production.assign", "production.catalog", "production.catalog.global", "production.audit", "production.export"]'::jsonb,
                   sensitive_flags_jsonb = '[]'::jsonb,
                   requires_mfa = TRUE,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'dept_head'
               AND deleted_at IS NULL;
            UPDATE user_role_assignments AS assignment
               SET data_scope = 'TENANT_ALL',
                   scope_entity_ids = '[]'::jsonb,
                   scope_branch_ids = '[]'::jsonb,
                   scope_dept_ids = '[]'::jsonb,
                   updated_at = NOW()
              FROM roles
             WHERE assignment.tenant_id = rec.id
               AND assignment.role_id = roles.id
               AND assignment.tenant_id = roles.tenant_id
               AND roles.code = 'dept_head'
               AND assignment.deleted_at IS NULL
               AND roles.deleted_at IS NULL;
          END LOOP;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
          rec RECORD;
        BEGIN
          FOR rec IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', rec.id::text, true);
            UPDATE roles
               SET permissions_jsonb = '["org.view", "emp.view", "emp.export", "attendance.view", "attendance.approve", "attendance.export", "leave.view", "leave.approve", "leave.export", "expense.view", "expense.approve", "expense.export", "exit.view", "exit.approve", "recruitment.view", "recruitment.create", "recruitment.approve", "performance.view", "performance.approve", "performance.export", "ai.copilot.use", "ai.analytics.query", "reports.view", "reports.export", "reports.custom.manage", "production.view", "production.approve", "production.export"]'::jsonb,
                   sensitive_flags_jsonb = '[]'::jsonb,
                   requires_mfa = FALSE,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'dept_head'
               AND deleted_at IS NULL;
            UPDATE user_role_assignments AS assignment
               SET data_scope = 'DEPT',
                   scope_entity_ids = '[]'::jsonb,
                   scope_branch_ids = '[]'::jsonb,
                   scope_dept_ids = '[]'::jsonb,
                   updated_at = NOW()
              FROM roles
             WHERE assignment.tenant_id = rec.id
               AND assignment.role_id = roles.id
               AND assignment.tenant_id = roles.tenant_id
               AND roles.code = 'dept_head'
               AND assignment.deleted_at IS NULL
               AND roles.deleted_at IS NULL;
          END LOOP;
        END
        $$;
        """
    )
