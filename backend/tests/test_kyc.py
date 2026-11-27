import asyncio
import hashlib
import hmac
import json
import uuid
from datetime import date, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.core.config import settings
from app.core.rate_limit import backend as limiter
from app.core.security import utcnow
from app.db.session import SessionFactory
from app.main import app
from app.modules.audit.models import AuditLog
from app.modules.audit.service import AuditService
from app.modules.identity.models import Pensioner
from app.modules.kyc.models import KycConsent, KycVerification, KycWebhookReceipt
from app.modules.kyc.policy import has_verified_kyc
from app.providers.kyc import IdentityClaims, IdentityEvidence, KycProviderFailure
from tests.conftest import auth


@pytest.fixture
async def subject(world, mock_kyc):
    pfa = await world.pfa()
    _, maker = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(maker)
    token = await world.register(p, live=False, with_pin=False, verified=False)
    mock_kyc.registry["NIN", p["nin"]] = IdentityClaims(p["first_name"], p["last_name"], date.fromisoformat(p["dob"]))
    return p, token, mock_kyc


async def consent(client, token, kind="NIN", **extra):
    r = await client.post("/identity/kyc/consents", headers=auth(token), json={
        "id_type": kind, "notice_version": settings.kyc_consent_version, "accepted": True, **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def verify(client, token, nin, cid, *, kind="nin", key=None, headers=None, **extra):
    return await client.post(f"/identity/kyc/verifications/{kind}", headers={
        **auth(token), "Idempotency-Key": key or uuid.uuid4().hex, **(headers or {})},
        json={"id_number": nin, "consent_id": cid, **extra})


async def test_registration_creates_credentials_without_provider_or_kyc(subject, client, monkeypatch):
    p, token, provider = subject
    async def fail(*_):
        raise AssertionError("Authentication must not invoke the identity provider")
    monkeypatch.setattr(provider, "verify", fail)
    me = (await client.get("/auth/me", headers=auth(token))).json()
    assert me["pensioner"]["kyc_status"] == "PENDING"
    assert (await client.get("/wallet", headers=auth(token))).status_code == 200
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(KycVerification)) == 0


async def test_consent_verify_status_audit_and_minimal_storage(subject, client):
    p, token, _ = subject
    cid = await consent(client, token)
    r = await verify(client, token, p["nin"], cid)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["status"] == "VERIFIED" and data["date_of_birth_match"]
    assert p["nin"] not in r.text and "identifier_hash" not in data
    assert (await client.get("/auth/me", headers=auth(token))).json()["pensioner"]["kyc_status"] == "VERIFIED"
    assert (await client.get(f"/identity/kyc/verifications/{data['id']}", headers=auth(token))).json() == data
    async with SessionFactory() as db:
        rows = (await db.scalars(select(AuditLog).where(AuditLog.action.like("kyc.%")))).all()
        assert {x.action for x in rows} == {"kyc.consent_granted", "kyc.verification_requested", "kyc.verification_completed"}
        assert p["nin"] not in json.dumps([x.new_value for x in rows])
        assert (await AuditService(db).verify_chain())["valid"]
        assert not {"raw_response", "photo", "id_number"}.intersection(KycVerification.__table__.columns.keys())


@pytest.mark.parametrize("value", [False, "true", 1])
async def test_explicit_boolean_consent_required(subject, client, value):
    _, token, _ = subject
    r = await client.post("/identity/kyc/consents", headers=auth(token), json={
        "id_type": "NIN", "notice_version": settings.kyc_consent_version, "accepted": value})
    assert r.status_code == 422


async def test_consent_type_version_expiry_and_revocation(subject, client):
    p, token, _ = subject
    wrong = await client.post("/identity/kyc/consents", headers=auth(token), json={
        "id_type": "NIN", "notice_version": "old", "accepted": True})
    assert wrong.status_code == 422
    cid = await consent(client, token, "BVN")
    assert (await verify(client, token, p["nin"], cid)).status_code == 403
    cid = await consent(client, token)
    async with SessionFactory() as db:
        await db.execute(update(KycConsent).where(KycConsent.id == uuid.UUID(cid)).values(expires_at=utcnow()-timedelta(seconds=1)))
        await db.commit()
    assert (await verify(client, token, p["nin"], cid)).status_code == 403
    cid = await consent(client, token)
    assert (await client.post(f"/identity/kyc/consents/{cid}/revoke", headers=auth(token))).status_code == 200
    assert (await verify(client, token, p["nin"], cid)).status_code == 403


async def test_no_auth_staff_and_other_user_access(subject, client, world):
    p, token, _ = subject
    cid = await consent(client, token)
    result = (await verify(client, token, p["nin"], cid)).json()
    path = f"/identity/kyc/verifications/{result['id']}"
    assert (await client.get(path)).status_code == 401
    root = await world.sysadmin()
    assert (await client.get(path, headers=auth(root))).status_code == 403
    pfa = await world.pfa("PFA2")
    _, maker = await world.staff("PFA_ADMIN", pfa)
    other = await world.register(await world.enroll(maker), verified=False, live=False, with_pin=False)
    assert (await client.get(path, headers=auth(other))).status_code == 404
    assert (await client.post(f"/identity/kyc/consents/{cid}/revoke", headers=auth(other))).status_code == 404
    assert (await verify(client, other, p["nin"], cid)).status_code == 403


async def test_revoked_session_cannot_verify(subject, client):
    p, token, _ = subject
    cid = await consent(client, token)
    await client.post("/auth/logout", headers=auth(token))
    assert (await verify(client, token, p["nin"], cid)).status_code == 401


async def test_idempotency_and_mismatch_rejection(subject, client, monkeypatch):
    p, token, provider = subject
    cid = await consent(client, token)
    original, calls = provider.verify, []
    async def count(*args):
        calls.append(args[0])
        return await original(*args)
    monkeypatch.setattr(provider, "verify", count)
    first = await verify(client, token, p["nin"], cid, key="one-request-key")
    again = await verify(client, token, p["nin"], cid, key="one-request-key")
    assert first.json() == again.json() and len(calls) == 1
    assert (await verify(client, token, "99999999999", cid, key="one-request-key")).status_code == 409
    bad = await verify(client, token, "99999999999", cid)
    assert bad.json()["status"] == "REJECTED" and len(calls) == 1


async def test_name_dob_and_not_found_mismatches(subject, client):
    p, token, provider = subject
    cid = await consent(client, token)
    for record in [IdentityClaims("Other", p["last_name"], date.fromisoformat(p["dob"])),
                   IdentityClaims(p["first_name"], p["last_name"], date(1960, 1, 1)), None]:
        if record:
            provider.registry["NIN", p["nin"]] = record
        else:
            provider.registry.pop(("NIN", p["nin"]))
        assert (await verify(client, token, p["nin"], cid)).json()["status"] == "REJECTED"


async def test_provider_failure_is_persisted_without_rejecting_identity(subject, client, monkeypatch):
    p, token, provider = subject
    cid = await consent(client, token)
    async def fail(*_):
        raise KycProviderFailure("provider_unavailable", retryable=True)
    monkeypatch.setattr(provider, "verify", fail)
    r = await verify(client, token, p["nin"], cid)
    assert r.json()["status"] == "ERROR" and r.json()["retryable"]
    assert (await client.get("/auth/me", headers=auth(token))).json()["pensioner"]["kyc_status"] == "PENDING"


async def test_concurrent_submission_and_revocation_cannot_be_overwritten(subject, client, monkeypatch):
    p, token, provider = subject
    cid = await consent(client, token)
    entered, release = asyncio.Event(), asyncio.Event()
    original = provider.verify
    async def blocked(*args):
        entered.set()
        await release.wait()
        return await original(*args)
    monkeypatch.setattr(provider, "verify", blocked)
    task = asyncio.create_task(verify(client, token, p["nin"], cid, key="inflight-request"))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        replay = await verify(client, token, p["nin"], cid, key="inflight-request")
        assert replay.json()["status"] == "PENDING"
        assert (await verify(client, token, p["nin"], cid)).status_code == 409
        await client.post(f"/identity/kyc/consents/{cid}/revoke", headers=auth(token))
    finally:
        release.set()
    result = await asyncio.wait_for(task, 5)
    assert result.json()["status"] == "CANCELLED"
    assert (await client.get("/auth/me", headers=auth(token))).json()["pensioner"]["kyc_status"] == "PENDING"


async def test_revoke_verified_consent_removes_eligibility(subject, client):
    p, token, _ = subject
    cid = await consent(client, token)
    await verify(client, token, p["nin"], cid)
    await client.post(f"/identity/kyc/consents/{cid}/revoke", headers=auth(token))
    assert (await client.get("/auth/me", headers=auth(token))).json()["pensioner"]["kyc_status"] == "PENDING"


async def test_expired_attempt_recovered_and_user_cannot_override_provider_fields(subject, client):
    p, token, _ = subject
    cid = await consent(client, token)
    assert (await verify(client, token, p["nin"], cid, first_name="Someone", provider="mock")).status_code == 422
    row = (await verify(client, token, p["nin"], cid)).json()
    async with SessionFactory() as db:
        await db.execute(update(KycVerification).where(KycVerification.id == uuid.UUID(row["id"])).values(
            status="PENDING", expires_at=utcnow()-timedelta(seconds=1)))
        await db.commit()
    r = await client.get(f"/identity/kyc/verifications/{row['id']}", headers=auth(token))
    assert r.json()["status"] == "ERROR" and r.json()["retryable"]


async def test_rate_limit_is_user_scoped_despite_spoofed_forwarded_ip(subject, client):
    p, token, _ = subject
    cid = await consent(client, token)
    await limiter.reset()
    try:
        results = []
        for i in range(6):
            r = await verify(client, token, p["nin"], cid, headers={
                "x-test-ratelimit": "1", "x-forwarded-for": f"203.0.113.{i}"})
            results.append(r.status_code)
        assert results == [201]*5 + [429] and r.headers["retry-after"]
    finally:
        await limiter.reset()


async def test_mock_provenance_not_eligible_in_production(subject, client, monkeypatch):
    p, token, _ = subject
    await verify(client, token, p["nin"], await consent(client, token))
    async with SessionFactory() as db:
        row = await db.get(Pensioner, uuid.UUID(p["id"]))
        assert has_verified_kyc(row)
        monkeypatch.setattr(settings, "environment", "production")
        assert not has_verified_kyc(row)


async def test_signed_webhooks_are_deduplicated_and_cannot_approve_rest_attempt(subject, client, monkeypatch):
    p, token, provider = subject
    provider.registry.pop(("NIN", p["nin"]))
    attempt = (await verify(client, token, p["nin"], await consent(client, token))).json()
    assert attempt["status"] == "REJECTED"
    monkeypatch.setattr(settings, "dojah_webhook_secret", SecretStr("test-hook-secret"))
    raw = json.dumps({"reference_id": attempt["id"], "verification_status": "Completed", "status": True}).encode()
    sig = hmac.new(b"test-hook-secret", raw, hashlib.sha256).hexdigest()
    async def post(body=raw, signature=sig, **headers):
        return await client.post("/webhooks/dojah", content=body, headers={"x-dojah-signature": signature, **headers})
    assert (await post()).json() == {"status": "ignored", "duplicate": False}
    assert (await post()).json()["duplicate"] is True
    assert (await post(raw+b" ")).status_code == 401
    assert (await post(signature="", **{"x-dojah-signature-v2": "known-static-hash"})).status_code == 401
    bad = b'{"reference_id":"r","reference_id":"duplicate","verification_status":"Completed","status":true}'
    badsig = hmac.new(b"test-hook-secret", bad, hashlib.sha256).hexdigest()
    assert (await post(bad, badsig)).status_code == 400
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(KycWebhookReceipt)) == 1
        assert await db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "kyc.webhook_ignored")) == 1
        assert (await db.get(KycVerification, uuid.UUID(attempt["id"]))).status == "REJECTED"


async def test_bvn_uses_separate_typed_consent_and_enrolled_identifier(subject, client):
    from app.core.security import blind_index, encrypt_field

    p, token, provider = subject
    number = "22222222222"
    async with SessionFactory() as db:
        await db.execute(update(Pensioner).where(Pensioner.id == uuid.UUID(p["id"])).values(
            bvn_hash=blind_index(number, namespace="bvn"), bvn_encrypted=encrypt_field(number)))
        await db.commit()
    provider.registry["BVN", number] = IdentityClaims(p["first_name"], p["last_name"], date.fromisoformat(p["dob"]))
    result = await verify(client, token, number, await consent(client, token, "BVN"), kind="bvn")
    assert result.status_code == 201 and result.json()["status"] == "VERIFIED"
    assert result.json()["id_type"] == "BVN" and number not in result.text


async def test_review_required_when_provider_has_no_dob_evidence(subject, client, monkeypatch):
    p, token, provider = subject
    async def review(*_):
        return IdentityEvidence(found=True, first_name_match=True, last_name_match=True,
                                first_name_confidence=100, last_name_confidence=100)
    monkeypatch.setattr(provider, "verify", review)
    result = await verify(client, token, p["nin"], await consent(client, token))
    assert result.json()["status"] == "REVIEW_REQUIRED" and result.json()["date_of_birth_match"] is None
    assert (await client.get("/auth/me", headers=auth(token))).json()["pensioner"]["kyc_status"] == "REVIEW_REQUIRED"


async def test_revoking_consent_blocks_withdrawal_and_auto_payout(world, client):
    from app.modules.wallet.service import WalletService
    from tests.test_wallet_payouts import link, withdraw

    token, _, _ = await world.paid_pensioner()
    account = (await link(client, token)).json()
    from tests.conftest import PIN
    assert (await client.patch(f"/wallet/linked-accounts/{account['id']}", headers=auth(token),
                               json={"auto_payout": True, "pin": PIN})).status_code == 200
    consents = (await client.get("/identity/kyc/consents", headers=auth(token))).json()
    await client.post(f"/identity/kyc/consents/{consents[0]['id']}/revoke", headers=auth(token))
    result = await withdraw(client, token, account["id"], 10_000_00)
    assert result.status_code == 422 and result.json()["error"]["code"] == "kyc_required"
    before = (await client.get("/wallet", headers=auth(token))).json()["balance"]
    async with SessionFactory() as db:
        assert await WalletService(db).run_auto_payouts() == 0
    assert (await client.get("/wallet", headers=auth(token))).json()["balance"] == before
