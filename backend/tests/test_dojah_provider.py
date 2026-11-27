from datetime import date

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.kyc.models import VerificationStatus
from app.modules.kyc.policy import match_identity
from app.providers.dojah import DojahKycProvider, verify_dojah_webhook
from app.providers.kyc import IdentityClaims, KycProviderFailure, MockKycProvider

CLAIMS = IdentityClaims("Ada", "Obi", date(1955, 5, 5))
NIN_ENTITY = {"first_name": "ADA", "last_name": "OBI", "date_of_birth": "1955-05-05"}
# Minimal documented BVN Validate fields; no guessed DOB property.
BVN_ENTITY = {"bvn": {"value": "2*****22222", "status": True},
              "first_name": {"confidence_value": 100, "status": True},
              "last_name": {"confidence_value": 100, "status": True}}


def config(**kw):
    kw.setdefault("dojah_retry_backoff_seconds", 0)
    return Settings(_env_file=None, identity_provider="dojah", dojah_app_id="test-app",
                    dojah_secret_key="test-backend-secret", **kw)


async def test_nin_contract_and_secret_headers(caplog):
    def handle(request):
        assert str(request.url).startswith("https://sandbox.dojah.io/api/v1/kyc/nin?")
        assert dict(request.url.params) == {"nin": "70123456789"}
        assert request.headers["AppId"] == "test-app"
        assert request.headers["Authorization"] == "test-backend-secret"
        return httpx.Response(200, json={"entity": {**NIN_ENTITY, "photo": "private-photo"}})

    result = await DojahKycProvider(config(), httpx.MockTransport(handle)).verify("NIN", "70123456789", CLAIMS)
    assert match_identity(result, CLAIMS)[0] == VerificationStatus.VERIFIED
    assert "private-photo" not in repr(result)
    assert "70123456789" not in caplog.text and "test-backend-secret" not in caplog.text


async def test_bvn_validate_contract_is_review_without_documented_dob_evidence():
    def handle(request):
        assert request.url.path == "/api/v1/kyc/bvn"
        assert dict(request.url.params) == {"bvn": "22222222222", "first_name": "Ada", "last_name": "Obi", "dob": "1955-05-05"}
        return httpx.Response(200, json={"entity": BVN_ENTITY})

    evidence = await DojahKycProvider(config(), httpx.MockTransport(handle)).verify("BVN", "22222222222", CLAIMS)
    status, matches = match_identity(evidence, CLAIMS)
    assert status == VerificationStatus.REVIEW_REQUIRED and matches == (True, True, None)


async def test_entitled_bvn_full_contract_and_production_host():
    def handle(request):
        assert request.url.host == "api.dojah.io" and request.url.path == "/api/v1/kyc/bvn/full"
        assert dict(request.url.params) == {"bvn": "22222222222"}
        return httpx.Response(200, json={"entity": NIN_ENTITY})

    evidence = await DojahKycProvider(config(dojah_environment="production", dojah_bvn_product="full"),
                                       httpx.MockTransport(handle)).verify("BVN", "22222222222", CLAIMS)
    assert match_identity(evidence, CLAIMS)[0] == VerificationStatus.VERIFIED


@pytest.mark.parametrize("entity", [None, {}, {**NIN_ENTITY, "first_name": " "},
                                       {**NIN_ENTITY, "date_of_birth": "05-05-1955"},
                                       {**NIN_ENTITY, "date_of_birth": "2099-01-01"},
                                       {**NIN_ENTITY, "first_name": 123}])
async def test_invalid_response_fails_closed(entity):
    provider = DojahKycProvider(config(), httpx.MockTransport(lambda _: httpx.Response(200, json={"entity": entity})))
    with pytest.raises(KycProviderFailure, match="invalid_response"):
        await provider.verify("NIN", "70123456789", CLAIMS)


@pytest.mark.parametrize("status,retryable,calls", [(400, False, 1), (401, False, 1), (402, False, 1), (403, False, 1),
                                                   (424, True, 1), (429, True, 1), (500, True, 1), (502, True, 2),
                                                   (503, True, 2), (504, True, 2), (302, False, 1)])
async def test_provider_errors_are_sanitized_and_no_redirects(status, retryable, calls):
    count = 0

    def handle(_):
        nonlocal count
        count += 1
        return httpx.Response(status, json={"error": "private identifier 70123456789, test-backend-secret"},
                              headers={"Location": "https://untrusted.invalid"})

    with pytest.raises(KycProviderFailure) as exc:
        await DojahKycProvider(config(), httpx.MockTransport(handle)).verify("NIN", "70123456789", CLAIMS)
    assert exc.value.code == "provider_unavailable" and exc.value.retryable is retryable
    assert "70123456789" not in str(exc.value) and count == calls


async def test_not_found_and_bvn_documented_400():
    for kind, status, body in [("NIN", 404, {}), ("BVN", 400, {"error": "BVN not found"})]:
        provider = DojahKycProvider(config(), httpx.MockTransport(lambda _: httpx.Response(status, json=body)))
        assert not (await provider.verify(kind, "22222222222", CLAIMS)).found


@pytest.mark.parametrize("bad_status", ["true", 1, None])
async def test_match_status_requires_boolean(bad_status):
    body = {**BVN_ENTITY, "bvn": {"value": "2*****22222", "status": bad_status}}
    provider = DojahKycProvider(config(), httpx.MockTransport(lambda _: httpx.Response(200, json={"entity": body})))
    with pytest.raises(KycProviderFailure, match="invalid_response"):
        await provider.verify("BVN", "22222222222", CLAIMS)


async def test_timeout_response_size_and_invalid_json():
    def timeout(request):
        raise httpx.ReadTimeout("Contains a sensitive URL", request=request)

    with pytest.raises(KycProviderFailure) as exc:
        await DojahKycProvider(config(), httpx.MockTransport(timeout)).verify("NIN", "70123456789", CLAIMS)
    assert exc.value.retryable
    for response in [httpx.Response(200, json={"entity": {**NIN_ENTITY, "photo": "x" * 2000}}),
                     httpx.Response(200, content=b'{"entity":{},"entity":{}}', headers={"content-type": "application/json"}),
                     httpx.Response(200, text="not-json")]:
        provider = DojahKycProvider(config(dojah_max_response_bytes=1024), httpx.MockTransport(lambda _: response))
        with pytest.raises(KycProviderFailure, match="invalid_response"):
            await provider.verify("NIN", "70123456789", CLAIMS)


async def test_mock_does_not_echo_submitted_identity_and_names_match_conservatively():
    provider = MockKycProvider()
    assert not (await provider.verify("NIN", "99999999999", CLAIMS)).found
    evidence = await provider.verify("NIN", "70123456789", CLAIMS)
    assert match_identity(evidence, CLAIMS)[0] == VerificationStatus.REJECTED
    assert match_identity(evidence, IdentityClaims("JOHN", "musa", date(1982, 1, 1)))[0] == VerificationStatus.VERIFIED


def test_configuration_guards_and_secret_repr():
    assert "test-backend-secret" not in repr(config())
    with pytest.raises(ValidationError):
        Settings(_env_file=None, identity_provider="dojah", dojah_app_id="", dojah_secret_key="")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", identity_provider="mock")
    with pytest.raises(ValidationError):
        config(environment="production", dojah_environment="sandbox")
    assert not verify_dojah_webhook(b"{}", "a" * 64, "")


async def test_transient_failure_is_retried_once_then_succeeds(caplog):
    calls = []

    def handle(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("reset", request=request)
        return httpx.Response(200, json={"entity": NIN_ENTITY})

    caplog.set_level("INFO", logger="pensa.kyc.dojah")
    evidence = await DojahKycProvider(config(), httpx.MockTransport(handle)).verify("NIN", "70123456789", CLAIMS)
    assert evidence.found and len(calls) == 2
    assert "outcome=retrying" in caplog.text and "outcome=found" in caplog.text


async def test_retries_can_be_disabled_and_are_bounded():
    count = 0

    def handle(_):
        nonlocal count
        count += 1
        return httpx.Response(503, json={})

    for retries, expected in [(0, 1), (2, 3)]:
        count = 0
        with pytest.raises(KycProviderFailure) as exc:
            await DojahKycProvider(config(dojah_max_retries=retries), httpx.MockTransport(handle)).verify("NIN", "70123456789", CLAIMS)
        assert exc.value.retryable and count == expected


async def test_operational_logs_never_contain_identifiers_or_secrets(caplog):
    caplog.set_level("DEBUG")
    responses = iter([httpx.Response(504), httpx.Response(200, json={"entity": NIN_ENTITY})])
    await DojahKycProvider(config(), httpx.MockTransport(lambda _: next(responses))).verify("NIN", "70123456789", CLAIMS)
    for secret in ["70123456789", "test-backend-secret", "test-app", "ADA", "OBI", "1955"]:
        assert secret not in caplog.text
    assert "kind=nin" in caplog.text and "http_status=504" in caplog.text


def test_retry_budget_must_fit_inside_attempt_ttl():
    with pytest.raises(ValidationError):
        config(dojah_timeout_seconds=30, dojah_max_retries=2, kyc_attempt_ttl_seconds=60)
    assert config(dojah_timeout_seconds=10, dojah_max_retries=1, kyc_attempt_ttl_seconds=120)


def test_summary_is_non_secret():
    summary = config(dojah_webhook_secret="hook-secret").kyc_summary()
    assert summary == {"provider": "dojah", "environment": "sandbox", "bvn_product": "validate", "webhook_signing": True}
    assert Settings(_env_file=None, identity_provider="mock").kyc_summary() == {"provider": "mock", "environment": "sandbox"}
