"""CI Gate: Verify zero ORM-to-PostgreSQL column drift and 100% FORCE RLS coverage.

Connects to a migrated PostgreSQL 16 database via `MIGRATION_DATABASE_URL` and asserts:
1. Every ORM table and column in `Base.metadata.tables` matches `information_schema.columns`.
2. Every tenant-scoped table enforces `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY`.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import src.ai.models  # noqa: F401
import src.attendance.models  # noqa: F401
import src.employees.models  # noqa: F401
import src.ess.models  # noqa: F401
import src.exits.models  # noqa: F401
import src.expenses.models  # noqa: F401
import src.identity.models  # noqa: F401
import src.integrations.models  # noqa: F401
import src.leave.models  # noqa: F401
import src.notifications.models  # noqa: F401
import src.onboarding.models  # noqa: F401
import src.org.models  # noqa: F401
import src.payroll.models  # noqa: F401
import src.performance.models  # noqa: F401
import src.platform.models  # noqa: F401
import src.production.models  # noqa: F401
import src.recruitment.models  # noqa: F401
import src.workflows.models  # noqa: F401
from src.core.config import settings
from src.core.models import Base

GLOBAL_NON_RLS_TABLES: frozenset[str] = frozenset(
    {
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
    }
)


async def verify_database_contract() -> int:
    engine = create_async_engine(settings.migration_database_url)
    try:
        async with engine.connect() as conn:
            col_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT table_name, column_name
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                        """
                    )
                )
            ).all()
            rls_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public' AND c.relkind = 'r'
                        """
                    )
                )
            ).all()
    finally:
        await engine.dispose()

    db_cols: dict[str, set[str]] = {}
    for tbl_name, col_name in col_rows:
        db_cols.setdefault(str(tbl_name), set()).add(str(col_name))

    rls_map: dict[str, tuple[bool, bool]] = {
        str(rel): (bool(rls), bool(force_rls)) for rel, rls, force_rls in rls_rows
    }

    errors: list[str] = []
    orm_tables = sorted(Base.metadata.tables.items())

    for tname, tbl in orm_tables:
        if tname not in db_cols:
            errors.append(f"Missing table in PostgreSQL: '{tname}'")
            continue

        orm_c = {c.name for c in tbl.columns}
        pg_c = db_cols[tname]
        missing_in_db = sorted(orm_c - pg_c)
        missing_in_orm = sorted(pg_c - orm_c)
        if missing_in_db or missing_in_orm:
            errors.append(
                f"Column drift on '{tname}': missing_in_db={missing_in_db}, "
                f"missing_in_orm={missing_in_orm}"
            )

        if tname not in GLOBAL_NON_RLS_TABLES:
            rls_enabled, force_enabled = rls_map.get(tname, (False, False))
            if not (rls_enabled and force_enabled):
                errors.append(
                    f"Table '{tname}' is missing ENABLE/FORCE ROW LEVEL SECURITY "
                    f"(rls={rls_enabled}, force={force_enabled})."
                )

    extra_db_tables = sorted(set(db_cols.keys()) - {t for t, _ in orm_tables} - {"alembic_version"})
    if extra_db_tables:
        errors.append(f"Unmapped PostgreSQL tables missing from ORM: {extra_db_tables}")

    if errors:
        for err in errors:
            print(f"SCHEMA CONTRACT ERROR: {err}", file=sys.stderr)
        return 1

    rls_count = len(orm_tables) - len(GLOBAL_NON_RLS_TABLES)
    print(
        f"PostgreSQL 16 schema contract verified: {len(orm_tables)} ORM tables matched "
        f"(0 column drift, {rls_count} FORCE RLS tables enforced)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(verify_database_contract()))
