"""Shared FastAPI dependencies: authentication and permission checks."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Unauthorized
from app.core.rate_limit import client_ip
from app.core.rbac import Perm, Principal
from app.core.security import decode_access_token, utcnow
from app.db.session import get_session
from app.modules.identity.models import AuthSession, Role, User

_bearer = HTTPBearer(auto_error=False)

DB = Annotated[AsyncSession, Depends(get_session)]


@dataclass(frozen=True, slots=True)
class RequestCtx:
    ip: str
    user_agent: str | None
    request_id: str | None


def request_ctx(request: Request) -> RequestCtx:
    return RequestCtx(ip=client_ip(request), user_agent=request.headers.get("user-agent"),
                      request_id=getattr(request.state, "request_id", None))


Ctx = Annotated[RequestCtx, Depends(request_ctx)]


async def current_principal(
    request: Request, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)], db: DB
) -> Principal:
    if creds is None:
        raise Unauthorized("Missing bearer token")
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Access token expired", code="token_expired")
    except jwt.InvalidTokenError:
        raise Unauthorized("Invalid access token")
    principal = Principal(
        user_id=uuid.UUID(payload["sub"]),
        role=Role(payload["role"]),
        pfa_id=uuid.UUID(payload["pfa"]) if payload.get("pfa") else None,
        session_id=uuid.UUID(payload["sid"]),
    )
    active = await db.scalar(select(AuthSession.id).join(User, User.id == AuthSession.user_id).where(
        AuthSession.id == principal.session_id, AuthSession.user_id == principal.user_id,
        AuthSession.revoked_at.is_(None), AuthSession.expires_at > utcnow(), User.is_active.is_(True),
        User.role == principal.role, User.pfa_id.is_not_distinct_from(principal.pfa_id)))
    if active is None:
        raise Unauthorized("Session expired. Please sign in again.", code="session_expired")
    request.state.user_id = str(principal.user_id)
    return principal


CurrentUser = Annotated[Principal, Depends(current_principal)]


def require(perm: Perm):
    async def _dep(principal: CurrentUser) -> Principal:
        principal.require(perm)
        return principal

    return _dep


def Authorized(perm: Perm):  # noqa: N802 - reads like a type in signatures
    return Annotated[Principal, Depends(require(perm))]
