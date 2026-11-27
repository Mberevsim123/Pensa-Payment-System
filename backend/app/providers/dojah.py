"""Dojah REST adapter. Contracts verified against docs.dojah.io on 2026-11-15.

NIN: /api/v1/kyc/nin. BVN Validate: /api/v1/kyc/bvn.
Entitled existing accounts may select BVN full: /api/v1/kyc/bvn/full.
No undocumented references, callback parameters or DOB response keys are assumed.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import random
import re
import time
from datetime import date

import httpx
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator

from app.core.config import Settings
from app.providers.kyc import IdType, IdentityClaims, IdentityEvidence, KycProviderFailure

# HTTPX logs query strings at INFO; httpcore DEBUG can expose authorization headers.
# Transport logs must not include NIN/BVN or backend API secrets, even in app debug mode.
for _logger in ("httpx", "httpcore"):
    logging.getLogger(_logger).setLevel(logging.WARNING)

HOSTS = {"sandbox": "https://sandbox.dojah.io", "production": "https://api.dojah.io"}

# Operational log: endpoint kind, HTTP status, outcome code, latency and attempt only.
# Never identifiers, names, dates of birth, response bodies, URLs or credentials.
log = logging.getLogger("pensa.kyc.dojah")

# Transient upstream/gateway failures that are safe to retry once for an idempotent GET.
# 424 (upstream registry failed) and 429 (rate limited) are surfaced as retryable to
# the user but are not hammered automatically.
_AUTO_RETRY_STATUSES = {502, 503, 504}


class _Transient(Exception):
    """Internal: a failure the adapter may retry within its time budget."""

    def __init__(self, status: int | None):
        self.status = status


class _IdentityEntity(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    first_name: str = Field(strict=True, min_length=1, max_length=160)
    last_name: str = Field(strict=True, min_length=1, max_length=160)
    date_of_birth: date

    @field_validator("first_name", "last_name")
    @classmethod
    def nonempty(cls, v):
        if not v.strip():
            raise ValueError("Missing name")
        return v

    @field_validator("date_of_birth", mode="before")
    @classmethod
    def iso_date(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Expected ISO calendar date")
        result = date.fromisoformat(value)
        if not date(1900, 1, 1) <= result <= date.today():
            raise ValueError("Invalid date of birth")
        return result


class _Match(BaseModel):
    status: StrictBool
    confidence_value: float = Field(strict=True, ge=0, le=100, allow_inf_nan=False)


class _Bvn(BaseModel):
    status: StrictBool
    value: str = Field(strict=True, min_length=1, max_length=32)


class _BvnValidation(BaseModel):
    bvn: _Bvn
    first_name: _Match
    last_name: _Match


def strict_json(raw: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("Non-finite JSON value")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


class DojahKycProvider:
    name = "dojah"

    def __init__(self, config: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.config, self.transport = config, transport
        self.environment = config.dojah_environment

    async def verify(self, id_type: IdType, number: str, claims: IdentityClaims) -> IdentityEvidence:
        kind = "nin" if id_type == "NIN" else f"bvn_{self.config.dojah_bvn_product}"
        attempts = self.config.dojah_max_retries + 1
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            status: int | None = None
            try:
                status, evidence = await self._attempt(id_type, number, claims)
                self._log(kind, status, "found" if evidence.found else "not_found", started, attempt)
                return evidence
            except _Transient as exc:
                status = exc.status
                if attempt < attempts:
                    self._log(kind, status, "retrying", started, attempt)
                    # Short jittered backoff keeps the whole call inside the pending-attempt TTL.
                    await asyncio.sleep(self.config.dojah_retry_backoff_seconds * (0.5 + random.random()))
                    continue
                self._log(kind, status, "provider_unavailable", started, attempt, level=logging.WARNING)
                raise KycProviderFailure("provider_unavailable", retryable=True) from None
            except KycProviderFailure as exc:
                self._log(kind, status, exc.code, started, attempt, level=logging.WARNING)
                raise
        raise KycProviderFailure("provider_unavailable", retryable=True)  # pragma: no cover

    @staticmethod
    def _log(kind: str, status: int | None, outcome: str, started: float, attempt: int, level: int = logging.INFO):
        log.log(level, "dojah kind=%s http_status=%s outcome=%s latency_ms=%.0f attempt=%d",
                kind, status if status is not None else "-", outcome, (time.perf_counter() - started) * 1000, attempt)

    async def _attempt(self, id_type: IdType, number: str, claims: IdentityClaims) -> tuple[int, IdentityEvidence]:
        path, params = "/api/v1/kyc/nin", {"nin": number}
        validate_bvn = id_type == "BVN" and self.config.dojah_bvn_product == "validate"
        if id_type == "BVN":
            path, params = "/api/v1/kyc/bvn/full", {"bvn": number}
            if validate_bvn:
                path = "/api/v1/kyc/bvn"
                params.update(first_name=claims.first_name, last_name=claims.last_name, dob=claims.date_of_birth.isoformat())
        try:
            async with asyncio.timeout(self.config.dojah_timeout_seconds), httpx.AsyncClient(
                base_url=HOSTS[self.environment], timeout=httpx.Timeout(self.config.dojah_timeout_seconds),
                follow_redirects=False, transport=self.transport, trust_env=False,
                headers={"Authorization": self.config.dojah_secret_key.get_secret_value(),
                         "AppId": self.config.dojah_app_id.get_secret_value(), "Accept": "application/json",
                         "User-Agent": "pensa-kyc/1.0"},
            ) as client:
                async with client.stream("GET", path, params=params) as response:
                    status = response.status_code
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > self.config.dojah_max_response_bytes:
                            raise KycProviderFailure("invalid_response")
                    if status == 404:
                        return status, IdentityEvidence(found=False)
                    if status == 400 and validate_bvn:
                        try:
                            if strict_json(bytes(raw)) == {"error": "BVN not found"}:
                                return status, IdentityEvidence(found=False)
                        except (ValueError, UnicodeError, RecursionError):
                            pass
                    if status in _AUTO_RETRY_STATUSES:
                        raise _Transient(status)
                    if status in {401, 403}:
                        # Credentials/entitlement problem: an operator must act; retrying cannot help.
                        raise KycProviderFailure("provider_unavailable", retryable=False)
                    if status != 200:
                        retryable = status in {408, 424, 429, 500}
                        raise KycProviderFailure("provider_unavailable", retryable=retryable)
                    content_type = response.headers.get("content-type", "").split(";")[0].strip()
                    if content_type != "application/json" and not content_type.endswith("+json"):
                        raise KycProviderFailure("invalid_response")
                    payload = strict_json(bytes(raw))
                    if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("entity"), dict):
                        raise KycProviderFailure("invalid_response")
                    if validate_bvn:
                        entity = _BvnValidation.model_validate(payload["entity"])
                        # The official example omits DOB evidence. Do not invent a
                        # 'dob' response property or silently equate missing with matched.
                        return status, IdentityEvidence(
                            found=entity.bvn.status, first_name_match=entity.first_name.status,
                            last_name_match=entity.last_name.status,
                            first_name_confidence=entity.first_name.confidence_value,
                            last_name_confidence=entity.last_name.confidence_value,
                        )
                    row = _IdentityEntity.model_validate(payload["entity"])
                    return status, IdentityEvidence(found=True, record=IdentityClaims(row.first_name, row.last_name, row.date_of_birth))
        except (httpx.TransportError, TimeoutError):
            raise _Transient(None) from None
        except (ValidationError, ValueError, UnicodeError, RecursionError):
            raise KycProviderFailure("invalid_response") from None


def verify_dojah_webhook(raw: bytes, signature: str | None, secret: str) -> bool:
    # Use the payload-bound signature, never the static signature-v2 hash.
    if not secret or not signature or not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
