"""Security audit remediation: dept-head scope, HR MFA, and global-table RLS.

Revision ID: 20261226_0024
Revises: 20261225_0023
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261226_0024"
down_revision: str | None = "20261225_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEPT_HEAD_PERMS = (
    '["org.view", "emp.view", "emp.edit", "emp.export", "attendance.view", "attendance.edit", '
    '"attendance.approve", "attendance.export", "leave.view", "leave.approve", "leave.export", '
    '"expense.view", "expense.approve", "exit.view", "exit.approve", "recruitment.view", '
    '"recruitment.feedback", "performance.view", "performance.edit", "performance.approve", '
    '"ai.copilot.use", "ai.analytics.query", "reports.view", "reports.export", '
    '"production.view", "production.approve", "production.export"]'
)


def upgrade() -> None:
    op.execute(
        f"""
        DO $$
        DECLARE
          rec RECORD;
        BEGIN
          FOR rec IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', rec.id::text, true);
            UPDATE roles
               SET permissions_jsonb = '{_DEPT_HEAD_PERMS}'::jsonb,
                   requires_mfa = TRUE,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code = 'dept_head'
               AND deleted_at IS NULL;
            UPDATE roles
               SET requires_mfa = TRUE,
                   updated_at = NOW()
             WHERE tenant_id = rec.id
               AND code IN ('hr_head', 'hr_executive')
               AND deleted_at IS NULL;
            UPDATE user_role_assignments AS assignment
               SET data_scope = 'DEPT',
                   scope_dept_ids = COALESCE(
                     (
                       SELECT jsonb_build_array(emp.dept_id::text)
                         FROM employees emp
                        WHERE emp.tenant_id = assignment.tenant_id
                          AND emp.membership_id = assignment.membership_id
                          AND emp.deleted_at IS NULL
                        LIMIT 1
                     ),
                     '[]'::jsonb
                   ),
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
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.auth_bootstrap() RETURNS boolean
        LANGUAGE sql STABLE AS $$
          SELECT current_setting('app.auth_bootstrap', true) = '1';
        $$;
        """
    )
    for table in (
        "identities",
        "tenants",
        "subscription_plans",
        "subscriptions",
        "support_access_grants",
        "platform_access_locks",
        "platform_workspace_deletions",
        "platform_audit_logs",
        "statutory_rule_packs",
        "statutory_rule_versions",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")

    op.execute(
        """
        CREATE POLICY identities_isolation ON identities
          USING (
            app.auth_bootstrap()
            OR id = app.current_identity_id()
            OR EXISTS (
              SELECT 1 FROM tenant_memberships m
               WHERE m.identity_id = identities.id
                 AND m.tenant_id = app.current_tenant_id()
            )
          )
          WITH CHECK (
            app.auth_bootstrap()
            OR id = app.current_identity_id()
            OR app.current_tenant_id() IS NOT NULL
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenants_isolation ON tenants
          USING (
            app.auth_bootstrap()
            OR id = app.current_tenant_id()
            OR EXISTS (
              SELECT 1 FROM tenant_memberships m
               WHERE m.tenant_id = tenants.id
                 AND m.identity_id = app.current_identity_id()
            )
          )
          WITH CHECK (app.auth_bootstrap() OR id = app.current_tenant_id());
        """
    )
    op.execute(
        """
        CREATE POLICY subscription_plans_read ON subscription_plans
          USING (true)
          WITH CHECK (app.auth_bootstrap());
        """
    )
    op.execute(
        """
        CREATE POLICY subscriptions_isolation ON subscriptions
          USING (app.auth_bootstrap() OR tenant_id = app.current_tenant_id())
          WITH CHECK (app.auth_bootstrap() OR tenant_id = app.current_tenant_id());
        """
    )
    op.execute(
        """
        CREATE POLICY support_grants_isolation ON support_access_grants
          USING (app.auth_bootstrap() OR tenant_id = app.current_tenant_id())
          WITH CHECK (app.auth_bootstrap() OR tenant_id = app.current_tenant_id());
        """
    )
    op.execute(
        """
        CREATE POLICY platform_locks_isolation ON platform_access_locks
          USING (app.auth_bootstrap() OR tenant_id = app.current_tenant_id())
          WITH CHECK (app.auth_bootstrap() OR tenant_id = app.current_tenant_id());
        """
    )
    op.execute(
        """
        CREATE POLICY platform_deletions_isolation ON platform_workspace_deletions
          USING (app.auth_bootstrap() OR tenant_id = app.current_tenant_id())
          WITH CHECK (app.auth_bootstrap() OR tenant_id = app.current_tenant_id());
        """
    )
    op.execute(
        """
        CREATE POLICY platform_audit_isolation ON platform_audit_logs
          USING (app.auth_bootstrap())
          WITH CHECK (app.auth_bootstrap());
        """
    )
    op.execute(
        """
        CREATE POLICY statutory_packs_read ON statutory_rule_packs
          USING (true)
          WITH CHECK (app.auth_bootstrap());
        """
    )
    op.execute(
        """
        CREATE POLICY statutory_versions_read ON statutory_rule_versions
          USING (true)
          WITH CHECK (app.auth_bootstrap());
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'karyahr_app') THEN
            GRANT EXECUTE ON FUNCTION app.auth_bootstrap() TO karyahr_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for policy, table in (
        ("identities_isolation", "identities"),
        ("tenants_isolation", "tenants"),
        ("subscription_plans_read", "subscription_plans"),
        ("subscriptions_isolation", "subscriptions"),
        ("support_grants_isolation", "support_access_grants"),
        ("platform_locks_isolation", "platform_access_locks"),
        ("platform_deletions_isolation", "platform_workspace_deletions"),
        ("platform_audit_isolation", "platform_audit_logs"),
        ("statutory_packs_read", "statutory_rule_packs"),
        ("statutory_versions_read", "statutory_rule_versions"),
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    op.execute("DROP FUNCTION IF EXISTS app.auth_bootstrap();")
