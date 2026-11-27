"""Payment provider integration (payouts to mobile-money / bank wallets).

`PaystackProvider` talks to the live Paystack Transfers API (NGN payouts to
NUBAN accounts, including OPay/PalmPay/Moniepoint mobile-money wallets).
`SandboxProvider` is a deterministic offline twin for development and tests."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx

from app.core.config import settings
from app.core.errors import BusinessRuleViolation, ProviderError

log = logging.getLogger("pensa.payments")

TransferStatus = Literal["pending", "success", "failed", "reversed"]

# NUBAN codes of mobile-money / e-wallet operators (everything else is a bank).
MOBILE_MONEY_CODES = {"999992": "OPay", "999991": "PalmPay", "50515": "Moniepoint MFB", "100004": "Paycom (OPay)",
                      "120001": "9mobile 9Payment Service Bank", "100002": "Paga"}


@dataclass(frozen=True)
class Institution:
    code: str
    name: str
    type: Literal["BANK", "MOBILE_MONEY"]


@dataclass(frozen=True)
class ResolvedAccount:
    account_number: str
    account_name: str
    institution_code: str


@dataclass(frozen=True)
class TransferResult:
    status: TransferStatus
    provider_reference: str | None
    message: str | None = None


@dataclass(frozen=True)
class WebhookEvent:
    reference: str
    status: TransferStatus
    provider_reference: str | None
    reason: str | None


class PaymentProvider(Protocol):
    name: str

    async def list_institutions(self) -> list[Institution]: ...
    async def resolve_account(self, account_number: str, institution_code: str, *,
                              hint_name: str | None = None) -> ResolvedAccount: ...
    async def create_recipient(self, account: ResolvedAccount) -> str: ...
    async def transfer(self, *, amount_kobo: int, recipient_code: str, reference: str, reason: str) -> TransferResult: ...
    async def verify_transfer(self, reference: str) -> TransferResult: ...
    def verify_webhook(self, raw_body: bytes, signature: str | None) -> bool: ...
    def parse_webhook(self, payload: dict) -> WebhookEvent | None: ...


def _status_from_paystack(raw: str | None) -> TransferStatus:
    if raw == "success":
        return "success"
    if raw == "reversed":
        return "reversed"
    if raw in {"failed", "abandoned", "rejected"}:
        return "failed"
    return "pending"  # pending, queued, otp, received, processing


class PaystackProvider:
    name = "paystack"

    def __init__(self, secret_key: str, base_url: str):
        if not secret_key:
            raise RuntimeError("PAYSTACK_SECRET_KEY is required when PAYMENT_PROVIDER=paystack")
        self._secret = secret_key
        self._client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(15.0, connect=5.0),
                                         headers={"Authorization": f"Bearer {secret_key}"})
        self._institutions: list[Institution] | None = None

    async def _call(self, method: str, path: str, **kw) -> dict:
        try:
            r = await self._client.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise ProviderError("Payment provider unreachable", details={"provider": self.name}) from e
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code in {408, 409, 429} or r.status_code >= 500:
            raise ProviderError("Payment provider error", details={"status": r.status_code})
        if r.status_code >= 400 or not body.get("status"):
            raise BusinessRuleViolation(body.get("message") or "Request rejected by payment provider",
                                        code="provider_rejected")
        return body["data"]

    async def list_institutions(self) -> list[Institution]:
        if self._institutions is None:
            data = await self._call("GET", "/bank", params={"country": "nigeria", "currency": "NGN", "perPage": 200})
            self._institutions = [
                Institution(b["code"], b["name"], "MOBILE_MONEY" if b["code"] in MOBILE_MONEY_CODES else "BANK")
                for b in data if b.get("active", True)
            ]
        return self._institutions

    async def resolve_account(self, account_number: str, institution_code: str, *,
                              hint_name: str | None = None) -> ResolvedAccount:
        d = await self._call("GET", "/bank/resolve",
                             params={"account_number": account_number, "bank_code": institution_code})
        return ResolvedAccount(d["account_number"], d["account_name"], institution_code)

    async def create_recipient(self, account: ResolvedAccount) -> str:
        d = await self._call("POST", "/transferrecipient", json={
            "type": "nuban", "name": account.account_name, "account_number": account.account_number,
            "bank_code": account.institution_code, "currency": "NGN",
        })
        return d["recipient_code"]

    async def transfer(self, *, amount_kobo: int, recipient_code: str, reference: str, reason: str) -> TransferResult:
        d = await self._call("POST", "/transfer", json={
            "source": "balance", "amount": amount_kobo, "recipient": recipient_code,
            "reference": reference, "reason": reason[:100], "currency": "NGN",
        })
        return TransferResult(_status_from_paystack(d.get("status")), d.get("transfer_code"), d.get("reason"))

    async def initialize_charge(self, reference: str, email: str, amount_kobo: int) -> dict:
        return await self._call("POST", "/transaction/initialize", json={
            "reference": reference, "email": email, "amount": str(amount_kobo), "currency": "NGN"})

    async def verify_charge(self, reference: str) -> dict:
        return await self._call("GET", f"/transaction/verify/{reference}")

    async def verify_transfer(self, reference: str) -> TransferResult:
        d = await self._call("GET", f"/transfer/verify/{reference}")
        return TransferResult(_status_from_paystack(d.get("status")), d.get("transfer_code"), d.get("reason"))

    def verify_webhook(self, raw_body: bytes, signature: str | None) -> bool:
        if not signature:
            return False
        expected = hmac.new(self._secret.encode(), raw_body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature)

    def verify_signed_webhook(self, raw_body: bytes, signature: str | None, signing_secret: str) -> bool:
        if not signature or not signing_secret:
            return False
        fields = [part.strip().split("=", 1) for part in signature.split(",") if "=" in part]
        timestamps = [v for k, v in fields if k == "t"]
        if len(timestamps) != 1 or not timestamps[0].isdigit():
            return False
        timestamp = timestamps[0]
        if abs(time.time() - int(timestamp)) > 300:
            return False
        expected = hmac.new(signing_secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha512).hexdigest()
        return any(hmac.compare_digest(expected, v.split(":", 1)[1])
                   for k, v in fields if k == "v1" and ":" in v)

    def parse_webhook(self, payload: dict) -> WebhookEvent | None:
        event = payload.get("event", "")
        if not event.startswith("transfer."):
            return None
        d = payload.get("data") or {}
        status: TransferStatus = {"transfer.success": "success", "transfer.failed": "failed",
                                  "transfer.reversed": "reversed"}.get(event, "pending")
        return WebhookEvent(d.get("reference", ""), status, d.get("transfer_code"),
                            d.get("reason") or event.split(".", 1)[1])


class SandboxProvider:
    """Deterministic simulator. Account numbers ending 0000 fail name-enquiry,
    ending 1111 resolve to a stranger's name (fails ownership check), ending
    9999 accept linking but transfers fail; everything else succeeds instantly."""

    name = "sandbox"
    WEBHOOK_SECRET = "sandbox-webhook-secret"
    _NAMES = ["ADAEZE OKAFOR", "IBRAHIM MUSA", "OLUWASEUN ADEYEMI", "CHINEDU EZE", "FATIMA BELLO", "EMEKA NWOSU"]
    _INSTITUTIONS = [
        Institution("999992", "OPay", "MOBILE_MONEY"), Institution("999991", "PalmPay", "MOBILE_MONEY"),
        Institution("50515", "Moniepoint MFB", "MOBILE_MONEY"), Institution("100002", "Paga", "MOBILE_MONEY"),
        Institution("044", "Access Bank", "BANK"), Institution("058", "Guaranty Trust Bank", "BANK"),
        Institution("057", "Zenith Bank", "BANK"), Institution("011", "First Bank of Nigeria", "BANK"),
        Institution("033", "United Bank For Africa", "BANK"), Institution("232", "Sterling Bank", "BANK"),
        Institution("50211", "Kuda Bank", "BANK"), Institution("035", "Wema Bank", "BANK"),
    ]

    def __init__(self) -> None:
        self._recipients: dict[str, str] = {}

    async def list_institutions(self) -> list[Institution]:
        return list(self._INSTITUTIONS)

    async def resolve_account(self, account_number: str, institution_code: str, *,
                              hint_name: str | None = None) -> ResolvedAccount:
        if institution_code not in {i.code for i in self._INSTITUTIONS}:
            raise BusinessRuleViolation("Unknown institution", code="provider_rejected")
        if account_number.endswith("0000"):
            raise BusinessRuleViolation("Could not resolve account name", code="provider_rejected")
        # Simulates the bank's name-enquiry: the account belongs to the caller unless it ends in 1111.
        if hint_name and not account_number.endswith("1111"):
            name = hint_name.upper()
        else:
            name = self._NAMES[int(account_number[-2:]) % len(self._NAMES)]
        return ResolvedAccount(account_number, name, institution_code)

    async def create_recipient(self, account: ResolvedAccount) -> str:
        code = "RCP_sbx" + hashlib.sha1(f"{account.institution_code}{account.account_number}".encode()).hexdigest()[:12]
        self._recipients[code] = account.account_number
        return code

    async def transfer(self, *, amount_kobo: int, recipient_code: str, reference: str, reason: str) -> TransferResult:
        acct = self._recipients.get(recipient_code, "")
        if acct.endswith("9999"):
            return TransferResult("failed", None, "Beneficiary account rejected the credit")
        return TransferResult("success", "TRF_sbx" + reference[-12:], None)

    async def verify_transfer(self, reference: str) -> TransferResult:
        return TransferResult("success", "TRF_sbx" + reference[-12:], None)

    def verify_webhook(self, raw_body: bytes, signature: str | None) -> bool:
        expected = hmac.new(self.WEBHOOK_SECRET.encode(), raw_body, hashlib.sha512).hexdigest()
        return bool(signature) and hmac.compare_digest(expected, signature)

    def parse_webhook(self, payload: dict) -> WebhookEvent | None:
        return PaystackProvider.parse_webhook(self, payload)  # same wire format

    @classmethod
    def sign(cls, payload: dict) -> tuple[bytes, str]:
        raw = json.dumps(payload).encode()
        return raw, hmac.new(cls.WEBHOOK_SECRET.encode(), raw, hashlib.sha512).hexdigest()


_provider: PaymentProvider | None = None


def get_payment_provider() -> PaymentProvider:
    global _provider
    if _provider is None:
        _provider = (PaystackProvider(settings.paystack_secret_key, settings.paystack_base_url)
                     if settings.payment_provider == "paystack" else SandboxProvider())
        log.info("payment provider: %s", _provider.name)
    return _provider
