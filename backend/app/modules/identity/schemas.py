from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.modules.identity.models import KycStatus, PensionerStatus, Role

PHONE_RE = re.compile(r"^\+?234[789][01]\d{8}$|^0[789][01]\d{8}$")
WEAK_PINS = {"0000", "1111", "2222", "3333", "4444", "5555", "6666", "7777", "8888", "9999", "1234", "4321",
             "1212", "0123", "2580"}


def normalize_phone(v: str) -> str:
    v = re.sub(r"[\s-]", "", v)
    if not PHONE_RE.match(v):
        raise ValueError("Enter a valid Nigerian mobile number")
    return "+234" + v[-10:]


def strong_password(v: str) -> str:
    if len(v) < 8 or not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
        raise ValueError("Password must be at least 8 characters and contain letters and numbers")
    return v


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------- auth
class RegisterIn(BaseModel):
    id_type: Literal["NIN", "BVN"] | None = None
    id_number: str | None = Field(None, pattern=r"^\d{11}$")
    date_of_birth: date | None = None
    phone: str
    email: EmailStr | None = None
    password: str

    _phone = field_validator("phone")(classmethod(lambda cls, v: normalize_phone(v)))
    _pw = field_validator("password")(classmethod(lambda cls, v: strong_password(v)))

    @field_validator("email")
    @classmethod
    def _lower(cls, v):
        return v.lower() if v else v


class LoginIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=254, description="Email or phone number")
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class SetPinIn(BaseModel):
    password: str
    pin: str = Field(pattern=r"^\d{4}$")

    @field_validator("pin")
    @classmethod
    def _not_weak(cls, v):
        if v in WEAK_PINS:
            raise ValueError("PIN is too easy to guess")
        return v


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str
    _pw = field_validator("new_password")(classmethod(lambda cls, v: strong_password(v)))


class PensionerBrief(ORM):
    id: uuid.UUID
    rsa_pin: str
    first_name: str
    last_name: str
    status: PensionerStatus
    kyc_status: KycStatus
    liveness_valid_until: datetime | None
    monthly_pension_kobo: int
    pfa_id: uuid.UUID


class MeOut(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str | None
    phone: str
    role: Role
    pfa_id: uuid.UUID | None
    pfa_name: str | None
    has_pin: bool
    permissions: list[str]
    pensioner: PensionerBrief | None


class SessionOut(ORM):
    id: uuid.UUID
    user_agent: str | None
    ip: str | None
    created_at: datetime
    expires_at: datetime
    current: bool = False


# ----------------------------------------------------------------- liveness
class LivenessChallengeOut(BaseModel):
    challenge_id: uuid.UUID
    actions: list[str]
    expires_at: datetime


class LivenessSubmitIn(BaseModel):
    challenge_id: uuid.UUID
    frames: list[str] = Field(min_length=1, max_length=5, description="Base64 JPEG/PNG, one per action")


class LivenessResultOut(BaseModel):
    passed: bool
    score: float
    valid_until: datetime | None
    attempts_left: int


# ----------------------------------------------------------------- back-office pensioner management
class PensionerEnrollIn(BaseModel):
    pfa_id: uuid.UUID | None = Field(None, description="Required for system admins; PFA admins use their own PFA")
    rsa_pin: str = Field(pattern=r"^PEN\d{12}$")
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    date_of_birth: date
    contact_phone: str
    address: str | None = Field(None, max_length=300)
    nin: str = Field(pattern=r"^\d{11}$")
    bvn: str | None = Field(None, pattern=r"^\d{11}$")
    monthly_pension_kobo: int = Field(gt=0, le=100_000_000_00)

    _phone = field_validator("contact_phone")(classmethod(lambda cls, v: normalize_phone(v)))

    @field_validator("date_of_birth")
    @classmethod
    def _adult(cls, v: date):
        if (date.today() - v).days < 18 * 365:
            raise ValueError("Pensioner must be an adult")
        return v


class PensionerOut(ORM):
    id: uuid.UUID
    pfa_id: uuid.UUID
    rsa_pin: str
    first_name: str
    last_name: str
    date_of_birth: date
    contact_phone: str
    address: str | None
    nin_masked: str
    bvn_masked: str | None
    monthly_pension_kobo: int
    status: PensionerStatus
    kyc_status: KycStatus
    liveness_valid_until: datetime | None
    registered: bool
    wallet_balance: int | None = None
    created_at: datetime


class PensionerStatusIn(BaseModel):
    status: PensionerStatus
    reason: str = Field(min_length=5, max_length=500)


class StaffCreateIn(BaseModel):
    full_name: str = Field(min_length=3, max_length=160)
    email: EmailStr
    phone: str
    password: str
    role: Literal["PFA_ADMIN", "PENCOM_OFFICIAL", "SYSTEM_ADMIN"]
    pfa_id: uuid.UUID | None = None

    _phone = field_validator("phone")(classmethod(lambda cls, v: normalize_phone(v)))
    _pw = field_validator("password")(classmethod(lambda cls, v: strong_password(v)))

    @field_validator("email")
    @classmethod
    def _lower(cls, v):
        return v.lower()


class StaffOut(ORM):
    id: uuid.UUID
    full_name: str
    email: str | None
    phone: str
    role: Role
    pfa_id: uuid.UUID | None
    is_active: bool
    created_at: datetime


class PfaIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9]{2,16}$")
    name: str = Field(min_length=3, max_length=160)
    pay_day: int = Field(25, ge=1, le=28)


class PfaOut(ORM):
    id: uuid.UUID
    code: str
    name: str
    pay_day: int
    is_active: bool
