from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.core.deps import DB, Authorized, Ctx, CurrentUser
from app.core.rate_limit import RateLimit
from app.core.rbac import Perm
from app.modules.identity import schemas as s
from app.modules.identity.models import KycStatus, PensionerStatus
from app.modules.identity.service import AuthService, LivenessService, PensionerAdminService

auth = APIRouter(prefix="/auth", tags=["auth"])


@auth.post("/register", response_model=s.TokenPair, status_code=201,
           dependencies=[Depends(RateLimit("register", limit=5, window=3600))])
async def register(data: s.RegisterIn, db: DB, ctx: Ctx):
    """Create an account with phone and password. Pension record linking is separate."""
    return await AuthService(db).register_pensioner(data, ctx)


@auth.post("/login", response_model=s.TokenPair, dependencies=[Depends(RateLimit("login", limit=10, window=300))])
async def login(data: s.LoginIn, db: DB, ctx: Ctx):
    return await AuthService(db).login(data, ctx)


@auth.post("/refresh", response_model=s.TokenPair, dependencies=[Depends(RateLimit("refresh", limit=30, window=60))])
async def refresh(data: s.RefreshIn, db: DB, ctx: Ctx):
    return await AuthService(db).refresh(data.refresh_token, ctx)


@auth.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(user: CurrentUser, db: DB):
    await AuthService(db).logout(user)


@auth.get("/me", response_model=s.MeOut)
async def me(user: CurrentUser, db: DB):
    return await AuthService(db).me(user)


@auth.put("/pin", status_code=204, dependencies=[Depends(RateLimit("pin", limit=5, window=300))])
async def set_pin(data: s.SetPinIn, user: CurrentUser, db: DB, ctx: Ctx):
    await AuthService(db).set_pin(user, data, ctx)


@auth.put("/password", status_code=204, dependencies=[Depends(RateLimit("password", limit=5, window=300))])
async def change_password(data: s.ChangePasswordIn, user: CurrentUser, db: DB, ctx: Ctx):
    await AuthService(db).change_password(user, data, ctx)


@auth.get("/sessions", response_model=list[s.SessionOut])
async def sessions(user: CurrentUser, db: DB):
    return await AuthService(db).list_sessions(user)


@auth.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(session_id: uuid.UUID, user: CurrentUser, db: DB):
    await AuthService(db).revoke_session(user, session_id)


# ------------------------------------------------------------------ liveness (pensioner)
liveness = APIRouter(prefix="/identity/liveness", tags=["identity"])


@liveness.post("/challenge", response_model=s.LivenessChallengeOut,
               dependencies=[Depends(RateLimit("liveness", limit=10, window=3600))])
async def liveness_challenge(user: Authorized(Perm.LIVENESS_SUBMIT_OWN), db: DB):
    return await LivenessService(db).issue(user)


@liveness.post("/verify", response_model=s.LivenessResultOut,
               dependencies=[Depends(RateLimit("liveness_verify", limit=10, window=3600))])
async def liveness_verify(data: s.LivenessSubmitIn, user: Authorized(Perm.LIVENESS_SUBMIT_OWN), db: DB, ctx: Ctx):
    return await LivenessService(db).submit(user, data, ctx)


# ------------------------------------------------------------------ back-office pensioners
pensioners = APIRouter(prefix="/admin/pensioners", tags=["admin: pensioners"])


@pensioners.post("", response_model=s.PensionerOut, status_code=201)
async def enroll(data: s.PensionerEnrollIn, user: Authorized(Perm.PENSIONER_ENROLL), db: DB, ctx: Ctx):
    return await PensionerAdminService(db).enroll(user, data, ctx)


@pensioners.get("")
async def list_pensioners(
    user: Authorized(Perm.PENSIONER_READ), db: DB,
    q: str | None = Query(None, max_length=60), status_: PensionerStatus | None = Query(None, alias="status"),
    kyc: KycStatus | None = None, liveness_expired: bool | None = None,
    limit: int = Query(25, ge=1, le=100), cursor: str | None = None,
):
    items, nxt = await PensionerAdminService(db).list(user, q=q, status=status_, kyc=kyc,
                                                      liveness_expired=liveness_expired, limit=limit, cursor=cursor)
    return {"items": items, "next_cursor": nxt}


@pensioners.get("/{pensioner_id}", response_model=s.PensionerOut)
async def get_pensioner(pensioner_id: uuid.UUID, user: Authorized(Perm.PENSIONER_READ), db: DB):
    return await PensionerAdminService(db).get(user, pensioner_id)


@pensioners.patch("/{pensioner_id}/status", response_model=s.PensionerOut)
async def set_pensioner_status(pensioner_id: uuid.UUID, data: s.PensionerStatusIn,
                               user: Authorized(Perm.PENSIONER_UPDATE_STATUS), db: DB, ctx: Ctx):
    return await PensionerAdminService(db).update_status(user, pensioner_id, data, ctx)
