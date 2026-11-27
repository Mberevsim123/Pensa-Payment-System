"""Payment provider webhooks. The signature is verified over the raw body
before anything is parsed; processing is idempotent (finalize_payout is a
no-op for already-settled transfers), so provider retries are harmless."""
from __future__ import annotations

import json
import logging
import re

from fastapi import APIRouter, Request

from app.core.config import settings
from app.core.deps import DB
from app.core.errors import NotFound, Unauthorized
from app.modules.audit.service import AuditService
from app.modules.wallet.service import WalletService
from app.providers.payments import get_payment_provider

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
log = logging.getLogger("pensa.webhooks")


@router.post("/payments")
async def payment_webhook(request: Request, db: DB):
    provider = get_payment_provider()
    raw = await request.body()
    sig = request.headers.get("x-paystack-signature")
    modern_sig = request.headers.get("paystack-signature")
    signing_secret = settings.paystack_webhook_secret.get_secret_value()
    if modern_sig and provider.name == "paystack":
        valid = provider.verify_signed_webhook(raw, modern_sig, signing_secret)
    else:
        valid = provider.verify_webhook(raw, sig)
    if not valid:
        raise Unauthorized("Invalid webhook signature")
    try:
        payload = json.loads(raw)
    except ValueError:
        return {"status": "ignored"}
    if isinstance(payload, dict) and payload.get("event") == "charge.success" and provider.name == "paystack":
        data = payload.get("data")
        reference = data.get("reference") if isinstance(data, dict) else None
        if isinstance(reference, str) and re.fullmatch(r"dep[0-9a-f]{32}", reference):
            try:
                await WalletService(db).finalize_deposit(reference)
            except NotFound:
                await db.rollback()
            return {"status": "ok"}
        return {"status": "ignored"}
    event = provider.parse_webhook(payload)
    if event is None or not event.reference:
        return {"status": "ignored"}
    try:
        await WalletService(db).finalize_payout(event.reference, event.status, event.provider_reference, event.reason)
    except NotFound:
        await db.rollback()
        await AuditService(db).record("webhook.unknown_reference", "webhook", event.reference,
                                      new={"status": event.status})
        await db.commit()
        log.warning("webhook for unknown reference %s", event.reference)
    return {"status": "ok"}
