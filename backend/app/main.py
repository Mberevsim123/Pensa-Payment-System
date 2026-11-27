from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import text

import app.bootstrap  # noqa: F401
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.db.session import SessionFactory, engine
from app.modules.admin.router import router as admin_router
from app.modules.disbursement.router import router as disbursement_router
from app.modules.identity.router import auth, liveness, pensioners
from app.modules.kyc.router import router as kyc_router
from app.modules.kyc.webhooks import router as kyc_webhooks_router
from app.modules.ledger.service import LedgerService
from app.modules.notifications.router import router as notifications_router
from app.modules.ussd.router import router as ussd_router
from app.modules.wallet.router import router as wallet_router
from app.modules.webhooks.router import router as webhooks_router

logging.basicConfig(level=logging.DEBUG if settings.debug else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pensa")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.is_production:
        raise RuntimeError("Production startup is disabled: liveness and external funding verification are not implemented")
    kyc = settings.kyc_summary()
    log.info("identity provider: %s", " ".join(f"{k}={v}" for k, v in kyc.items()))
    if kyc["provider"] == "dojah" and kyc["environment"] == "sandbox" and settings.environment != "test":
        log.warning("Dojah SANDBOX is active: identity results are test data and do not prove real identities")
    async with SessionFactory() as s:
        await LedgerService(s).ensure_system_accounts()
        await s.commit()
    tasks = []
    if settings.run_background_jobs and settings.environment != "test":
        from app.jobs import start_background_jobs

        tasks = start_background_jobs()
    yield
    for t in tasks:
        t.cancel()
    await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Digital wallet integration for seamless pension disbursement (Nigeria).",
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url=None,
)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                   allow_headers=["*"], allow_credentials=False)


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    request.state.request_id = rid
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    log.info("%s %s -> %s (%.1fms) rid=%s", request.method, request.url.path, response.status_code,
             (time.perf_counter() - start) * 1000, rid)
    return response


register_error_handlers(app)
for r in (auth, liveness, wallet_router, notifications_router, pensioners, disbursement_router, admin_router,
          webhooks_router, ussd_router, kyc_router, kyc_webhooks_router):
    app.include_router(r, prefix=settings.api_prefix)


@app.get("/health", tags=["ops"])
async def health():
    async with SessionFactory() as s:
        await s.execute(text("SELECT 1"))
    return {"status": "ok", "env": settings.environment, "kyc": {k: v for k, v in settings.kyc_summary().items() if k in {"provider", "environment"}}}
