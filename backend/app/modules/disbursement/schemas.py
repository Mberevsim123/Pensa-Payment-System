from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.modules.disbursement.models import ItemStatus, OverrideStatus, RunStatus, RunTrigger, SkipReason


class RunCreateIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", examples=["2026-11"])
    pfa_id: uuid.UUID | None = None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    pfa_id: uuid.UUID
    period: str
    scheduled_date: date
    trigger: RunTrigger
    status: RunStatus
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    eligible_count: int
    skipped_count: int
    paid_count: int
    failed_count: int
    total_amount: int
    paid_amount: int
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class RunItemOut(BaseModel):
    id: uuid.UUID
    pensioner_id: uuid.UUID
    pensioner_name: str
    rsa_pin: str
    amount: int
    status: ItemStatus
    reason: SkipReason | None
    transaction_id: uuid.UUID | None


class RunItemPage(BaseModel):
    items: list[RunItemOut]
    next_cursor: str | None


class OverrideCreateIn(BaseModel):
    pensioner_id: uuid.UUID
    amount_kobo: int = Field(gt=0)
    reason: str = Field(min_length=10, max_length=1000)


class OverrideDecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(None, max_length=500)


class OverrideOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    pfa_id: uuid.UUID
    pensioner_id: uuid.UUID
    pensioner_name: str | None = None
    amount: int
    reason: str
    status: OverrideStatus
    maker_id: uuid.UUID
    l1_checker_id: uuid.UUID | None
    l2_checker_id: uuid.UUID | None
    rejected_by: uuid.UUID | None
    rejection_reason: str | None
    transaction_id: uuid.UUID | None
    created_at: datetime
