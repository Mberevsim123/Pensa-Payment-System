from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app.core.config import settings
from app.core.deps import DB, Ctx, CurrentUser
from app.core.rate_limit import RateLimit
from app.modules.kyc import schemas as s
from app.modules.kyc.service import KycService
from app.providers.kyc import KycProvider, get_kyc_provider

router = APIRouter(prefix="/identity/kyc", tags=["identity: kyc"])
Provider = Annotated[KycProvider, Depends(get_kyc_provider)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")]


async def verification_limit(user: CurrentUser, request: Request):
    # Resolve authentication first so this limit keys on user, never a spoofable X-Forwarded-For.
    await RateLimit("kyc_verify", limit=5, window=3600)(request)


async def consent_limit(user: CurrentUser, request: Request):
    await RateLimit("kyc_consent", limit=10, window=3600)(request)


async def read_limit(user: CurrentUser, request: Request):
    await RateLimit("kyc_read", limit=60, window=60)(request)


@router.get("/notice")
async def notice():
    return {"version": settings.kyc_consent_version, "purpose": "pension_identity_verification",
            "text": "With your permission, Pensa sends your NIN or BVN, and where required your enrolled name "
                    "and date of birth, to its identity provider to verify eligibility for pension payments. "
                    "Consent is optional and can be revoked. Verification is required before money movement. "
                    "Revocation stops further checks and removes eligibility based on that consent. "
                    "Verification and consent audit records are retained; raw provider records and photos are not.",
            "provider": "mock" if settings.identity_provider in {"mock", "sandbox"} else "dojah",
            "environment": settings.dojah_environment if settings.identity_provider == "dojah" else "sandbox"}


@router.post("/consents", response_model=s.ConsentOut, status_code=201, dependencies=[Depends(consent_limit)])
async def consent(data: s.ConsentIn, user: CurrentUser, db: DB, ctx: Ctx):
    return await KycService(db).grant_consent(user, data, ctx)


@router.get("/consents", response_model=list[s.ConsentOut], dependencies=[Depends(read_limit)])
async def consents(user: CurrentUser, db: DB):
    return await KycService(db).list_consents(user)


@router.post("/consents/{consent_id}/revoke", response_model=s.ConsentOut, dependencies=[Depends(consent_limit)])
async def revoke(consent_id: uuid.UUID, user: CurrentUser, db: DB, ctx: Ctx):
    return await KycService(db).revoke_consent(user, consent_id, ctx)


@router.post("/verifications/nin", response_model=s.VerificationOut, status_code=201,
             dependencies=[Depends(verification_limit)])
async def nin(data: s.VerifyIn, user: CurrentUser, db: DB, ctx: Ctx, provider: Provider, key: Key):
    return await KycService(db).verify(user, "NIN", data, key, provider, ctx)


@router.post("/verifications/bvn", response_model=s.VerificationOut, status_code=201,
             dependencies=[Depends(verification_limit)])
async def bvn(data: s.VerifyIn, user: CurrentUser, db: DB, ctx: Ctx, provider: Provider, key: Key):
    return await KycService(db).verify(user, "BVN", data, key, provider, ctx)


@router.get("/verifications", response_model=list[s.VerificationOut], dependencies=[Depends(read_limit)])
async def verifications(user: CurrentUser, db: DB, ctx: Ctx):
    return await KycService(db).list_verifications(user, ctx)


@router.get("/verifications/{verification_id}", response_model=s.VerificationOut, dependencies=[Depends(read_limit)])
async def verification(verification_id: uuid.UUID, user: CurrentUser, db: DB, ctx: Ctx):
    return await KycService(db).get_verification(user, verification_id, ctx)
