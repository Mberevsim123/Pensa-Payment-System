from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.ledger.models import TxStatus, TxType
from app.modules.wallet.models import LinkedAccountType


class InstitutionOut(BaseModel):
    code: str
    name: str
    type: Literal["BANK", "MOBILE_MONEY"]


class ResolveIn(BaseModel):
    institution_code: str = Field(pattern=r"^\d{3,6}$")
    account_number: str = Field(pattern=r"^\d{10}$")


class ResolveOut(BaseModel):
    account_name: str
    name_matches: bool


class LinkAccountIn(ResolveIn):
    make_default: bool = True


class LinkedAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    type: LinkedAccountType
    institution_code: str
    institution_name: str
    account_last4: str
    account_name: str
    is_default: bool
    auto_payout: bool
    created_at: datetime


class UpdateLinkedAccountIn(BaseModel):
    is_default: bool | None = None
    auto_payout: bool | None = None
    pin: str | None = Field(None, pattern=r"^\d{4}$", description="Required to turn on auto-payout")


class WithdrawIn(BaseModel):
    linked_account_id: uuid.UUID
    amount_kobo: int = Field(gt=0)
    pin: str = Field(pattern=r"^\d{4}$")
    narration: str | None = Field(None, max_length=80)


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    reference: str
    type: TxType
    status: TxStatus
    direction: Literal["CREDIT", "DEBIT"]
    amount: int
    currency: str
    description: str | None
    failure_reason: str | None
    created_at: datetime
    completed_at: datetime | None


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    next_cursor: str | None


class WalletSummaryOut(BaseModel):
    wallet_id: uuid.UUID
    balance: int
    currency: str
    status: str
    monthly_pension_kobo: int
    next_payment_date: date
    pfa_name: str
    kyc_status: str
    liveness_valid_until: datetime | None
    liveness_required: bool
    default_account: LinkedAccountOut | None
    total_received_kobo: int
    recent: list[TransactionOut]


class TransferIn(BaseModel):
    phone: str
    recipient_id: uuid.UUID
    amount_kobo: int = Field(gt=0)
    pin: str = Field(pattern=r"^\d{4}$")

    @classmethod
    def normalized_phone(cls, phone: str) -> str:
        from app.modules.identity.schemas import normalize_phone
        return normalize_phone(phone)


class TransferRecipientIn(BaseModel):
    phone: str


class TransferRecipientOut(BaseModel):
    id: uuid.UUID
    name: str


class DepositIn(BaseModel):
    email: EmailStr
    amount_kobo: int = Field(ge=10000, le=500000000)


class DepositOut(BaseModel):
    reference: str
    status: TxStatus
    authorization_url: str | None = None
