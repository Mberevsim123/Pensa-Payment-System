"""Authenticated receipt of documented Dojah widget events.

The NIN/BVN REST APIs are synchronous and do not document callback references.
Widget callbacks are deliberately NOT allowed to approve these REST attempts.
This receiver authenticates, validates and deduplicates deliveries for auditing;
a future widget flow needs its own server-created reference binding and matching.
"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.core.deps import DB
from app.core.errors import DomainError, RateLimited, Unauthorized
from app.core.rate_limit import backend as limiter
from app.core.security import blind_index
from app.modules.audit.service import AuditService
from app.modules.kyc.models import KycWebhookReceipt
from app.modules.kyc.schemas import DojahWebhookIn
from app.providers.dojah import strict_json, verify_dojah_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


async def webhook_limit(request: Request):
    # A caller-controlled forwarded header cannot create fresh webhook quotas.
    peer = request.client.host if request.client else "unknown"
    if await limiter.hit(f"dojah_webhook_peer:{peer}", 60) > 120:
        raise RateLimited("Too many webhook requests", details={"retry_after": 60})


@router.post("/dojah", dependencies=[Depends(webhook_limit)])
async def dojah_webhook(request: Request, db: DB):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 256_000:
            raise DomainError("Webhook payload exceeds the allowed size", code="payload_too_large")
    if not verify_dojah_webhook(bytes(raw), request.headers.get("x-dojah-signature"),
                               settings.dojah_webhook_secret.get_secret_value()):
        raise Unauthorized("Invalid webhook signature")
    try:
        data = DojahWebhookIn.model_validate(strict_json(bytes(raw)))
    except (ValidationError, ValueError, UnicodeError, RecursionError):
        raise DomainError("Invalid Dojah webhook payload", code="invalid_webhook") from None
    digest = hashlib.sha256(raw).hexdigest()
    receipt_id = await db.scalar(insert(KycWebhookReceipt).values(
        payload_hash=digest, reference_hash=blind_index(data.reference_id, namespace="dojah-webhook")
    ).on_conflict_do_nothing(index_elements=[KycWebhookReceipt.payload_hash]).returning(KycWebhookReceipt.id))
    if receipt_id:
        await AuditService(db).record("kyc.webhook_ignored", "kyc_webhook", receipt_id,
                                      new={"reason": "no_registered_widget_flow", "payload_hash": digest},
                                      request_id=getattr(request.state, "request_id", "")[:64])
    await db.commit()
    return {"status": "ignored", "duplicate": receipt_id is None}
