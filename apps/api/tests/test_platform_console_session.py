"""Platform Console session RLS bootstrap and workspace slug login matching."""

from __future__ import annotations

import inspect

from src.core.database import get_platform_console_db, get_platform_db
from src.identity.service import workspace_matches_request
from src.platform import console_router


def test_platform_console_db_activates_auth_bootstrap() -> None:
    source = inspect.getsource(get_platform_console_db)
    assert "activate_auth_bootstrap" in source


def test_shared_platform_db_stays_fail_closed() -> None:
    source = inspect.getsource(get_platform_db)
    assert "activate_auth_bootstrap" not in source


def test_console_handlers_use_bootstrapped_session() -> None:
    source = inspect.getsource(console_router)
    assert "Depends(get_platform_console_db, scope=\"function\")" in source
    assert "Depends(get_platform_db, scope=\"function\")" not in source


def test_workspace_login_matches_slug_or_name() -> None:
    assert workspace_matches_request(
        tenant_slug="acme-india",
        tenant_name="Acme Technologies India Pvt Ltd",
        requested="acme-india",
    )
    assert workspace_matches_request(
        tenant_slug="acme-india",
        tenant_name="Acme Technologies India Pvt Ltd",
        requested="Acme Technologies India Pvt Ltd",
    )
    assert workspace_matches_request(
        tenant_slug="acme-india",
        tenant_name="Acme Technologies India Pvt Ltd",
        requested="  acme technologies india pvt ltd  ",
    )
    assert not workspace_matches_request(
        tenant_slug="acme-india",
        tenant_name="Acme Technologies India Pvt Ltd",
        requested="other-workspace",
    )
    assert not workspace_matches_request(
        tenant_slug="acme-india",
        tenant_name="Acme Technologies India Pvt Ltd",
        requested="   ",
    )
