"""Domain errors mapped to a single JSON error envelope."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class NotFound(DomainError):
    status_code, code = 404, "not_found"


class Conflict(DomainError):
    status_code, code = 409, "conflict"


class Unauthorized(DomainError):
    status_code, code = 401, "unauthorized"


class Forbidden(DomainError):
    status_code, code = 403, "forbidden"


class InsufficientFunds(DomainError):
    status_code, code = 422, "insufficient_funds"


class BusinessRuleViolation(DomainError):
    status_code, code = 422, "business_rule_violation"


class RateLimited(DomainError):
    status_code, code = 429, "rate_limited"


class ProviderError(DomainError):
    status_code, code = 502, "provider_error"


def _envelope(code: str, message: str, details: dict | None = None, request_id: str | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}, "request_id": request_id}}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(request: Request, exc: DomainError):
        headers = {"Retry-After": str(exc.details.get("retry_after", 60))} if isinstance(exc, RateLimited) else None
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(exc.code, exc.message, exc.details, getattr(request.state, "request_id", None)),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(
            status_code=422,
            content=_envelope("validation_error", "Request validation failed", {"errors": errors},
                              getattr(request.state, "request_id", None)),
        )

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError):
        # Constraint violations that slipped past service checks (e.g. concurrent duplicates).
        return JSONResponse(
            status_code=409,
            content=_envelope("integrity_conflict", "The request conflicts with existing data",
                              request_id=getattr(request.state, "request_id", None)),
        )
