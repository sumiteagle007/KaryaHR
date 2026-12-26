"""Standardized API exception hierarchy and FastAPI handlers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


@dataclass
class FieldError:
    """Structured per-field validation error."""

    field: str
    message: str


@dataclass
class AppError(Exception):
    """Base application error carrying machine code, HTTP status, and plain-English message."""

    code: str
    message: str
    status_code: int = status.HTTP_400_BAD_REQUEST
    field_errors: list[FieldError] = field(default_factory=list)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Authentication required.", code: str = "UNAUTHORIZED") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_401_UNAUTHORIZED)


class ForbiddenError(AppError):
    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
        code: str = "FORBIDDEN",
    ) -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_403_FORBIDDEN)


class NotFoundError(AppError):
    def __init__(self, message: str = "Requested resource was not found.", code: str = "NOT_FOUND") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_404_NOT_FOUND)


class ConflictError(AppError):
    def __init__(self, message: str, code: str = "CONFLICT") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_409_CONFLICT)


class ValidationError(AppError):
    def __init__(self, message: str, code: str = "VALIDATION_ERROR") -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class RateLimitError(AppError):
    def __init__(
        self,
        message: str = "Too many attempts. Please wait 5 minutes before trying again.",
        code: str = "RATE_LIMITED",
        retry_after_seconds: int = 300,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        self.retry_after_seconds = retry_after_seconds


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def register_exception_handlers(app: FastAPI) -> None:
    """Register unified JSON error envelope handlers on the FastAPI app."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        headers: dict[str, str] | None = None
        if isinstance(exc, RateLimitError):
            headers = {"Retry-After": str(exc.retry_after_seconds)}
        return JSONResponse(
            status_code=exc.status_code,
            headers=headers,
            content={
                "code": exc.code,
                "message": exc.message,
                "field_errors": [{"field": fe.field, "message": fe.message} for fe in exc.field_errors],
                "request_id": _request_id(request),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors: list[dict[str, Any]] = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", []) if part != "body")
            errors.append({"field": loc or "request", "message": err.get("msg", "Invalid value")})
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "code": "VALIDATION_ERROR",
                "message": "Please review the highlighted fields and try again.",
                "field_errors": errors,
                "request_id": _request_id(request),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        _ = exc
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "code": "INTERNAL_ERROR",
                "message": "Something went wrong. Please try again.",
                "field_errors": [],
                "request_id": _request_id(request),
            },
        )
