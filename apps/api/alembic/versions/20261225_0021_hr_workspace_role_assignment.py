"""Let HR Head and HR Executive view and create workspace roles.

Revision ID: 20261225_0021
Revises: 20261225_0020
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261225_0021"
down_revision: str | None = "20261225_0020"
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
               SET permissions_jsonb = '["org.view", "org.create", "org.edit", "roles.view", "roles.create", "workflows.view", "workflows.create", "workflows.edit", "emp.view", "emp.create", "emp.edit", "emp.approve", "emp.export", "emp.delete", "emp.compensation.view", "emp.compensation.create", "emp.compensation.edit", "emp.compensation.export", "attendance.view", "attendance.create", "attendance.edit", "attendance.approve", "attendance.export", "leave.view", "leave.create", "leave.edit", "leave.approve", "leave.export", "payroll.run.view", "exit.view", "exit.create", "exit.edit", "exit.approve", "exit.export", "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.approve", "recruitment.export", "recruitment.delete", "performance.view", "performance.cycle.manage", "performance.edit", "performance.approve", "performance.export", "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm", "reports.view", "reports.export", "reports.custom.manage", "audit.view", "production.view", "production.create", "production.edit", "production.approve", "production.assign", "production.catalog", "production.catalog.global", "production.audit", "production.export"]'::jsonb,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'hr_head'
               AND deleted_at IS NULL;
            UPDATE roles
               SET permissions_jsonb = '["org.view", "roles.view", "roles.create", "emp.view", "emp.create", "emp.edit", "emp.export", "attendance.view", "attendance.create", "attendance.edit", "attendance.export", "leave.view", "leave.create", "leave.edit", "leave.export", "exit.view", "exit.create", "exit.edit", "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.export", "performance.view", "ai.copilot.use", "ai.analytics.query", "reports.view", "reports.export", "production.view", "production.export"]'::jsonb,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'hr_executive'
               AND deleted_at IS NULL;
          END LOOP;
        END $$;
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
               SET permissions_jsonb = '["org.view", "org.create", "org.edit", "workflows.view", "workflows.create", "workflows.edit", "emp.view", "emp.create", "emp.edit", "emp.approve", "emp.export", "emp.delete", "emp.compensation.view", "emp.compensation.create", "emp.compensation.edit", "emp.compensation.export", "attendance.view", "attendance.create", "attendance.edit", "attendance.approve", "attendance.export", "leave.view", "leave.create", "leave.edit", "leave.approve", "leave.export", "payroll.run.view", "exit.view", "exit.create", "exit.edit", "exit.approve", "exit.export", "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.approve", "recruitment.export", "recruitment.delete", "performance.view", "performance.cycle.manage", "performance.edit", "performance.approve", "performance.export", "ai.copilot.use", "ai.analytics.query", "ai.draft.confirm", "reports.view", "reports.export", "reports.custom.manage", "audit.view", "production.view", "production.create", "production.edit", "production.approve", "production.assign", "production.catalog", "production.catalog.global", "production.audit", "production.export"]'::jsonb,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'hr_head'
               AND deleted_at IS NULL;
            UPDATE roles
               SET permissions_jsonb = '["org.view", "emp.view", "emp.create", "emp.edit", "emp.export", "attendance.view", "attendance.create", "attendance.edit", "attendance.export", "leave.view", "leave.create", "leave.edit", "leave.export", "exit.view", "exit.create", "exit.edit", "recruitment.view", "recruitment.create", "recruitment.edit", "recruitment.export", "performance.view", "ai.copilot.use", "ai.analytics.query", "reports.view", "reports.export", "production.view", "production.export"]'::jsonb,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'hr_executive'
               AND deleted_at IS NULL;
          END LOOP;
        END $$;
        """
    )
