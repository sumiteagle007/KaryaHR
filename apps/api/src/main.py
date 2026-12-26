"""KaryaHR FastAPI Application Entrypoint (OpenAPI 3.1)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from src.ai.router import router as ai_router
from src.attendance.router import router as attendance_router
from src.builders.router import router as builders_router
from src.core.config import settings
from src.core.exceptions import register_exception_handlers
from src.employees.router import router as employees_router
from src.ess.router import router as ess_router
from src.exits.router import router as exits_router
from src.expenses.router import router as expenses_router
from src.identity.router import router as identity_router
from src.integrations.router import router as integrations_router
from src.leave.router import router as leave_router
from src.notifications.router import router as notifications_router
from src.onboarding.router import router as onboarding_router
from src.org.router import router as org_router
from src.payroll.router import router as payroll_router
from src.performance.router import router as performance_router
from src.platform.console_router import router as platform_console_router
from src.platform.router import router as platform_router
from src.production.router import router as production_router
from src.recruitment.router import router as recruitment_router
from src.reports.router import router as reports_router
from src.workflows.router import router as workflows_router

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def _request_host(request: Request) -> str:
    return (request.headers.get("host") or "").split(":")[0].strip().lower()


def _is_loopback_health_check(request: Request, host: str) -> bool:
    """Allow the image HEALTHCHECK, which calls /health on loopback.

    Public Host pinning stays in force for every other path and for /health
    requests that did not originate on the container loopback interface.
    """
    if request.url.path != "/health" or host not in _LOOPBACK_HOSTS:
        return False
    client_host = (request.client.host if request.client else "").strip().lower()
    return client_host in _LOOPBACK_HOSTS


def create_app() -> FastAPI:
    """Construct and configure the KaryaHR FastAPI modular monolith."""
    docs_enabled = settings.app_env.strip().lower() in {"development", "dev", "test", "local"}
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Commercial Multi-Tenant SaaS HRMS for SMEs.",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.openapi_version = "3.1.0"

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        host = _request_host(request)
        allowed_hosts = {h.strip().lower() for h in settings.allowed_hosts if h.strip()}
        if settings.public_app_host:
            allowed_hosts.add(settings.public_app_host)
        if settings.is_dev_env:
            allowed_hosts.update({"localhost", "127.0.0.1", "testserver"})
        if (
            allowed_hosts
            and host
            and host not in allowed_hosts
            and not _is_loopback_health_check(request, host)
        ):
            return Response(status_code=400, content="Invalid Host header.")
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > 3_000_000:
            return Response(status_code=413, content="Request body is too large.")
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        if not settings.is_dev_env:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    register_exception_handlers(app)

    @app.get("/health", tags=["Health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    app.include_router(identity_router, prefix=settings.api_v1_prefix)
    app.include_router(platform_router, prefix=settings.api_v1_prefix)
    app.include_router(platform_console_router, prefix=settings.api_v1_prefix)
    app.include_router(org_router, prefix=settings.api_v1_prefix)
    app.include_router(employees_router, prefix=settings.api_v1_prefix)
    app.include_router(workflows_router, prefix=settings.api_v1_prefix)
    app.include_router(attendance_router, prefix=settings.api_v1_prefix)
    app.include_router(leave_router, prefix=settings.api_v1_prefix)
    app.include_router(payroll_router, prefix=settings.api_v1_prefix)
    app.include_router(ess_router, prefix=settings.api_v1_prefix)
    app.include_router(exits_router, prefix=settings.api_v1_prefix)
    app.include_router(expenses_router, prefix=settings.api_v1_prefix)
    app.include_router(onboarding_router, prefix=settings.api_v1_prefix)
    app.include_router(builders_router, prefix=settings.api_v1_prefix)
    app.include_router(recruitment_router, prefix=settings.api_v1_prefix)
    app.include_router(performance_router, prefix=settings.api_v1_prefix)
    app.include_router(ai_router, prefix=settings.api_v1_prefix)
    app.include_router(integrations_router, prefix=settings.api_v1_prefix)
    app.include_router(notifications_router, prefix=settings.api_v1_prefix)
    app.include_router(reports_router, prefix=settings.api_v1_prefix)
    app.include_router(production_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
