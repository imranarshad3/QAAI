"""Consistent API error shape, per API_SPECIFICATION.md."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.redaction import redact


class AppError(HTTPException):
    code = "APP_ERROR"

    def __init__(self, message: str, *, status_code: int = 400, code: str | None = None,
                 details: list[Any] | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.message = message
        self.code = code or self.code
        self.details = details or []


class NotFound(AppError):
    def __init__(self, resource: str, resource_id: str = ""):
        super().__init__(
            f"{resource} was not found.", status_code=404, code="NOT_FOUND",
            details=[{"resource": resource, "id": resource_id}] if resource_id else [],
        )


class ValidationFailed(AppError):
    def __init__(self, message: str, details: list[Any] | None = None):
        super().__init__(message, status_code=422, code="VALIDATION_ERROR", details=details)


class Conflict(AppError):
    def __init__(self, message: str, details: list[Any] | None = None):
        super().__init__(message, status_code=409, code="CONFLICT", details=details)


class ScopeViolation(AppError):
    """Raised when a browser action would leave the approved scope."""

    def __init__(self, message: str, details: list[Any] | None = None):
        super().__init__(message, status_code=403, code="SCOPE_VIOLATION", details=details)


class ApprovalRequired(AppError):
    def __init__(self, message: str, details: list[Any] | None = None):
        super().__init__(message, status_code=403, code="APPROVAL_REQUIRED", details=details)


class ProviderError(AppError):
    def __init__(self, message: str, code: str = "PROVIDER_ERROR", status_code: int = 502,
                 details: list[Any] | None = None):
        super().__init__(message, status_code=status_code, code=code, details=details)


def _body(code: str, message: str, details: list[Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": redact(details or [])}}


def register_error_handlers(app: Any) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_r: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code,
                            content=_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_r: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(str(p) for p in e.get("loc", ())), "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_body("VALIDATION_ERROR", "The request could not be validated.", details),
        )

    @app.exception_handler(HTTPException)
    async def _http(_r: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 401: "UNAUTHENTICATED", 403: "FORBIDDEN",
                413: "PAYLOAD_TOO_LARGE", 429: "RATE_LIMITED"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(status_code=exc.status_code, content=_body(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unhandled(_r: Request, exc: Exception) -> JSONResponse:
        # Message is generic: internal details go to the redacted log, not the client.
        import logging
        logging.getLogger("verity").exception("unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content=_body("INTERNAL_ERROR", "An unexpected error occurred."),
        )
