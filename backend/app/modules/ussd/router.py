"""USSD channel for feature-phone pensioners (Africa's Talking request format).

Menu depth never exceeds 2 levels (NFR: <= 3):
    1 Balance          -> PIN -> END
    2 Last pension     -> PIN -> END
    3 Mini statement   -> PIN -> END
    4 Next payment     -> PIN -> END
    5 Proof of life    -> PIN -> END
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Form, Header
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import DB
from app.core.errors import DomainError, Unauthorized
from app.core.security import utcnow
from app.modules.identity.models import Pensioner, Pfa, User
from app.modules.identity.schemas import normalize_phone
from app.modules.identity.service import verify_transaction_pin
from app.modules.ledger.models import Account, LedgerTransaction, TxType
from app.modules.ledger.service import CREDIT_TYPES_FOR_PENSIONER, LedgerService
from app.modules.notifications.service import naira
from app.modules.wallet.service import next_pay_date

router = APIRouter(prefix="/ussd", tags=["ussd"])
MENU = "CON Pensa Pension\n1. Check balance\n2. Last pension payment\n3. Mini statement\n4. Next payment\n5. Proof of life"


@router.post("", response_class=PlainTextResponse)
async def ussd(db: DB, sessionId: str = Form(...), phoneNumber: str = Form(...),  # noqa: N803
               text: str = Form(""), x_ussd_key: str | None = Header(None)):
    if not settings.ussd_api_key or not hmac.compare_digest(x_ussd_key or "", settings.ussd_api_key):
        raise Unauthorized("Invalid USSD gateway key")
    parts = [p for p in text.split("*") if p] if text else []
    if not parts:
        return MENU
    choice = parts[0]
    if choice not in {"1", "2", "3", "4", "5"}:
        return "END Invalid option."
    if len(parts) == 1:
        return "CON Enter your 4-digit Pensa PIN"
    try:
        phone = normalize_phone(phoneNumber)
    except ValueError:
        return "END Unsupported phone number."
    row = (await db.execute(select(User, Pensioner, Account).join(Pensioner, Pensioner.user_id == User.id)
                            .join(Account, Account.pensioner_id == Pensioner.id).where(User.phone == phone))).first()
    if row is None:
        return "END This number is not registered on Pensa. Please contact your PFA."
    user, pensioner, wallet = row
    if not user.is_active:
        return "END This account is unavailable. Please contact your PFA."
    try:
        await verify_transaction_pin(db, user.id, parts[1])
    except DomainError as e:
        return f"END {e.message}"

    if choice == "1":
        return f"END Pensa balance: {naira(wallet.balance)}"
    if choice == "2":
        tx = await db.scalar(select(LedgerTransaction).where(
            LedgerTransaction.pensioner_id == pensioner.id,
            LedgerTransaction.type.in_([TxType.DISBURSEMENT, TxType.OVERRIDE_DISBURSEMENT]))
            .order_by(LedgerTransaction.created_at.desc()).limit(1))
        if tx is None:
            return "END No pension payment yet."
        return f"END Last pension: {naira(tx.amount)} on {tx.created_at:%d %b %Y} ({tx.status.value.lower()})"
    if choice == "4":
        pfa = await db.get(Pfa, pensioner.pfa_id)
        if not pfa:
            return "END Payment schedule unavailable. Please contact your PFA."
        return f"END Next scheduled payment: {next_pay_date(pfa.pay_day):%d %b %Y}. Subject to eligibility."
    if choice == "5":
        valid_until = pensioner.liveness_valid_until
        if not valid_until or valid_until <= utcnow():
            return "END Proof of life is due. Please use the app or contact your PFA."
        return f"END Proof of life valid until {valid_until:%d %b %Y}."
    rows, _ = await LedgerService(db).history(pensioner.id, limit=3, cursor=None)
    if not rows:
        return "END No transactions yet."
    lines = [f"{t.created_at:%d/%m} {'+' if t.type in CREDIT_TYPES_FOR_PENSIONER else '-'}{naira(t.amount)}"
             for t in rows]
    return "END " + "\n".join(lines)
