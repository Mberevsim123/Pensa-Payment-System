"""Provider contract and deterministic, fail-closed localhost fixtures."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.core.config import settings

IdType = Literal["NIN", "BVN"]


@dataclass(frozen=True)
class IdentityClaims:
    first_name: str
    last_name: str
    date_of_birth: date


@dataclass(frozen=True)
class IdentityEvidence:
    found: bool
    record: IdentityClaims | None = None
    first_name_match: bool | None = None
    last_name_match: bool | None = None
    first_name_confidence: float | None = None
    last_name_confidence: float | None = None
    date_of_birth_match: bool | None = None


class KycProviderFailure(Exception):
    """Only controlled codes cross the adapter boundary; never provider bodies/URLs."""

    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.code, self.retryable = code, retryable


class KycProvider(Protocol):
    name: str
    environment: str

    async def verify(self, id_type: IdType, number: str, claims: IdentityClaims) -> IdentityEvidence: ...


class _MockRecord(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    date_of_birth: date


class MockKycProvider:
    name, environment = "mock", "sandbox"

    def __init__(self, fixtures: str = ""):
        self.registry: dict[tuple[str, str], IdentityClaims] = {
            ("NIN", "70123456789"): IdentityClaims("John", "Musa", date(1982, 1, 1)),
            ("BVN", "22222222222"): IdentityClaims("John", "Musa", date(1997, 5, 16)),
            ("NIN", "12345678915"): IdentityClaims("Uche", "Nwosu", date(1953, 4, 16)),
        }
        if fixtures:
            try:
                for key, value in json.loads(fixtures).items():
                    kind, number = key.split(":")
                    if kind not in {"NIN", "BVN"} or len(number) != 11 or not number.isascii() or not number.isdigit():
                        raise ValueError
                    row = _MockRecord.model_validate(value)
                    self.registry[kind, number] = IdentityClaims(row.first_name, row.last_name, row.date_of_birth)
            except (ValueError, TypeError, AttributeError):
                raise RuntimeError("Invalid KYC_MOCK_IDENTITIES synthetic fixture configuration") from None

    async def verify(self, id_type: IdType, number: str, claims: IdentityClaims) -> IdentityEvidence:
        # Never derive the result from the submitted claims. Unknown fixtures fail.
        record = self.registry.get((id_type, number))
        return IdentityEvidence(found=record is not None, record=record)


def get_kyc_provider() -> KycProvider:
    if settings.identity_provider in {"mock", "sandbox"}:
        return MockKycProvider(settings.kyc_mock_identities.get_secret_value())
    from app.providers.dojah import DojahKycProvider

    return DojahKycProvider(settings)
