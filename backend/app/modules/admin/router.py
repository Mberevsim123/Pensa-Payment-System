from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.core.deps import DB, Authorized, Ctx
from app.core.rbac import Perm
from app.modules.admin.service import AdminService, FlaggedOut, FundPoolIn
from app.modules.audit.service import AuditService
from app.modules.identity import schemas as ids

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/dashboard")
async def dashboard(user: Authorized(Perm.DASHBOARD_READ), db: DB):
    return await AdminService(db).dashboard(user)


@router.get("/flagged", response_model=list[FlaggedOut])
async def flagged_accounts(user: Authorized(Perm.DASHBOARD_READ), db: DB, limit: int = Query(100, ge=1, le=500)):
    return await AdminService(db).flagged(user, limit)


@router.get("/pfas", response_model=list[ids.PfaOut])
async def list_pfas(user: Authorized(Perm.DASHBOARD_READ), db: DB):
    return await AdminService(db).list_pfas(user)


@router.post("/pfas", response_model=ids.PfaOut, status_code=201)
async def create_pfa(data: ids.PfaIn, user: Authorized(Perm.PFA_MANAGE), db: DB, ctx: Ctx):
    return await AdminService(db).create_pfa(user, data, ctx)


@router.get("/pfas/{pfa_id}/pool")
async def pool_balance(pfa_id: uuid.UUID, user: Authorized(Perm.DASHBOARD_READ), db: DB):
    return await AdminService(db).pool(user, pfa_id)


@router.post("/pfas/{pfa_id}/pool/fund", status_code=201)
async def fund_pool(pfa_id: uuid.UUID, data: FundPoolIn, user: Authorized(Perm.POOL_FUND), db: DB, ctx: Ctx):
    return await AdminService(db).fund_pool(user, pfa_id, data, ctx)


@router.get("/staff", response_model=list[ids.StaffOut])
async def list_staff(user: Authorized(Perm.USER_MANAGE), db: DB):
    return await AdminService(db).list_staff()


@router.post("/staff", response_model=ids.StaffOut, status_code=201)
async def create_staff(data: ids.StaffCreateIn, user: Authorized(Perm.USER_MANAGE), db: DB, ctx: Ctx):
    return await AdminService(db).create_staff(user, data, ctx)


class ActiveIn(BaseModel):
    is_active: bool


@router.patch("/staff/{user_id}", response_model=ids.StaffOut)
async def set_staff_active(user_id: uuid.UUID, data: ActiveIn, user: Authorized(Perm.USER_MANAGE), db: DB, ctx: Ctx):
    return await AdminService(db).set_staff_active(user, user_id, data.is_active, ctx)


# ------------------------------------------------------------------ audit (PenCom compliance view)
class AuditOut(BaseModel):
    id: int
    actor_id: uuid.UUID | None
    actor_role: str | None
    action: str
    entity_type: str
    entity_id: str | None
    old_value: dict | None
    new_value: dict | None
    ip: str | None
    created_at: datetime
    hash: str

    model_config = {"from_attributes": True}


@router.get("/audit", response_model=list[AuditOut], tags=["admin: audit"])
async def audit_logs(user: Authorized(Perm.AUDIT_READ), db: DB, entity_type: str | None = None,
                     entity_id: str | None = None, action: str | None = None, actor_id: uuid.UUID | None = None,
                     before_id: int | None = None, limit: int = Query(50, ge=1, le=200)):
    return await AuditService(db).list(entity_type=entity_type, entity_id=entity_id, action=action,
                                       actor_id=actor_id, before_id=before_id, limit=limit)


@router.get("/audit/verify", tags=["admin: audit"])
async def verify_audit_chain(user: Authorized(Perm.AUDIT_READ), db: DB):
    """Recomputes the SHA-256 hash chain over the whole audit log."""
    return await AuditService(db).verify_chain()
