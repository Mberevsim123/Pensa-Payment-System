from __future__ import annotations

import uuid

from fastapi import APIRouter, Query

from app.core.deps import DB, Authorized, Ctx, CurrentUser
from app.core.errors import DomainError
from app.core.rbac import Perm
from app.modules.disbursement import schemas as s
from app.modules.disbursement.models import ItemStatus, OverrideStatus, RunStatus
from app.modules.disbursement.service import DisbursementService

router = APIRouter(prefix="/admin/disbursements", tags=["admin: disbursements"])


@router.post("/runs", response_model=s.RunOut, status_code=201)
async def create_run(data: s.RunCreateIn, user: Authorized(Perm.RUN_CREATE), db: DB, ctx: Ctx):
    pfa_id = user.pfa_scope or data.pfa_id
    if pfa_id is None:
        raise DomainError("pfa_id is required", code="pfa_required")
    return await DisbursementService(db).create_run(user, pfa_id, data.period, ctx=ctx)


@router.get("/runs", response_model=list[s.RunOut])
async def list_runs(user: Authorized(Perm.RUN_READ), db: DB, status: RunStatus | None = None,
                    limit: int = Query(20, ge=1, le=100)):
    return await DisbursementService(db).list_runs(user, status=status, limit=limit)


@router.get("/runs/{run_id}", response_model=s.RunOut)
async def get_run(run_id: uuid.UUID, user: Authorized(Perm.RUN_READ), db: DB):
    return await DisbursementService(db).get_run(user, run_id)


@router.get("/runs/{run_id}/items", response_model=s.RunItemPage)
async def run_items(run_id: uuid.UUID, user: Authorized(Perm.RUN_READ), db: DB,
                    status: list[ItemStatus] | None = Query(None), limit: int = Query(50, ge=1, le=200),
                    cursor: str | None = None):
    """Use status=FAILED&status=SKIPPED for the exception report."""
    return await DisbursementService(db).run_items(user, run_id, statuses=status, limit=limit, cursor=cursor)


@router.post("/runs/{run_id}/approve", response_model=s.RunOut)
async def approve_run(run_id: uuid.UUID, user: Authorized(Perm.RUN_APPROVE), db: DB, ctx: Ctx):
    return await DisbursementService(db).approve_run(user, run_id, ctx)


@router.post("/runs/{run_id}/execute", response_model=s.RunOut)
async def execute_run(run_id: uuid.UUID, user: Authorized(Perm.RUN_EXECUTE), db: DB, ctx: Ctx):
    return await DisbursementService(db).execute_run(user, run_id, ctx)


@router.post("/runs/{run_id}/cancel", response_model=s.RunOut)
async def cancel_run(run_id: uuid.UUID, user: Authorized(Perm.RUN_CREATE), db: DB, ctx: Ctx):
    return await DisbursementService(db).cancel_run(user, run_id, ctx)


# ------------------------------------------------------------------ overrides (maker-checker)
@router.post("/overrides", response_model=s.OverrideOut, status_code=201)
async def create_override(data: s.OverrideCreateIn, user: Authorized(Perm.OVERRIDE_CREATE), db: DB, ctx: Ctx):
    return await DisbursementService(db).create_override(user, data, ctx)


@router.get("/overrides", response_model=list[s.OverrideOut])
async def list_overrides(user: CurrentUser, db: DB, status: OverrideStatus | None = None,
                         limit: int = Query(50, ge=1, le=200)):
    if not (user.has(Perm.OVERRIDE_CREATE) or user.has(Perm.OVERRIDE_APPROVE_L1) or user.has(Perm.OVERRIDE_APPROVE_L2)):
        user.require(Perm.OVERRIDE_APPROVE_L2)
    return await DisbursementService(db).list_overrides(user, status=status, limit=limit)


@router.post("/overrides/{override_id}/decision", response_model=s.OverrideOut)
async def decide_override(override_id: uuid.UUID, data: s.OverrideDecisionIn, user: CurrentUser, db: DB, ctx: Ctx):
    if not (user.has(Perm.OVERRIDE_APPROVE_L1) or user.has(Perm.OVERRIDE_APPROVE_L2)):
        user.require(Perm.OVERRIDE_APPROVE_L1)
    return await DisbursementService(db).decide_override(user, override_id, data, ctx)
