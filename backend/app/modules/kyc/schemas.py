from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.modules.kyc.models import VerificationStatus


class ConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_type: Literal["NIN", "BVN"]
    notice_version: str = Field(min_length=1, max_length=40)
    accepted: StrictBool

    @field_validator("accepted")
    @classmethod
    def explicit_consent(cls, value):
        if not value:
            raise ValueError("Explicit consent is required")
        return value


class ConsentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    id_type: str
    notice_version: str
    purpose: str
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    consent_id: uuid.UUID
    id_number: str = Field(pattern=r"^[0-9]{11}$", repr=False)


class VerificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    consent_id: uuid.UUID
    id_type: str
    identifier_masked: str
    provider: str
    environment: str
    status: VerificationStatus
    reason_code: str | None
    retryable: bool
    first_name_match: bool | None
    last_name_match: bool | None
    date_of_birth_match: bool | None
    created_at: datetime
    completed_at: datetime | None


class DojahWebhookIn(BaseModel):
    reference_id: str = Field(min_length=1, max_length=128)
    verification_status: Literal["Ongoing", "Pending", "Completed", "Failed", "Abandoned"]
    status: StrictBool
