import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.db.session import SessionFactory
from app.providers.payments import SandboxProvider, TransferResult, get_payment_provider
from tests.conftest import PIN, auth
from tests.test_disbursement import ledger_is_balanced


async def link(client, tok, number="8031234567", code="999992"):
    return await client.post("/wallet/linked-accounts", headers=auth(tok),
                             json={"institution_code": code, "account_number": number})


def withdraw(client, tok, acct_id, amount, key=None, pin=PIN):
    return client.post("/wallet/withdrawals", headers={**auth(tok), "Idempotency-Key": key or uuid.uuid4().hex},
                       json={"linked_account_id": acct_id, "amount_kobo": amount, "pin": pin})


async def test_link_account_requires_name_match(world, client):
    tok, _, _ = await world.paid_pensioner()
    bad = await link(client, tok, "8030001111")  # sandbox resolves *1111 to a stranger
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "name_mismatch"
    ok = await link(client, tok)
    assert ok.status_code == 201 and ok.json()["is_default"] and ok.json()["type"] == "MOBILE_MONEY"
    assert (await link(client, tok)).status_code == 409


async def test_successful_withdrawal_settles_and_is_idempotent(world, client):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    r1 = await withdraw(client, tok, acct["id"], 30_000_00, key="key-abc-123")
    assert r1.status_code == 201 and r1.json()["status"] == "SUCCESS" and r1.json()["direction"] == "DEBIT"
    r2 = await withdraw(client, tok, acct["id"], 30_000_00, key="key-abc-123")  # client retry
    assert r2.json()["id"] == r1.json()["id"]
    r3 = await withdraw(client, tok, acct["id"], 10_000_00, key="key-abc-123")  # key reused for other payload
    assert r3.status_code == 409
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 70_000_00
    assert await ledger_is_balanced()


async def test_failed_transfer_is_reversed(world, client):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok, "8035559999")).json()  # sandbox fails transfers to *9999
    r = await withdraw(client, tok, acct["id"], 25_000_00)
    assert r.json()["status"] == "FAILED" and r.json()["failure_reason"]
    hist = (await client.get("/wallet/transactions", headers=auth(tok))).json()["items"]
    assert hist[0]["type"] == "PAYOUT_REVERSAL" and hist[0]["direction"] == "CREDIT"
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 100_000_00
    assert await ledger_is_balanced()


async def test_pin_and_balance_guards(world, client):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    r = await withdraw(client, tok, acct["id"], 10_000_00, pin="9137")
    assert r.status_code == 401 and r.json()["error"]["details"]["attempts_left"] == 4
    r = await withdraw(client, tok, acct["id"], 500_000_00)
    assert r.status_code == 422 and r.json()["error"]["code"] == "insufficient_funds"
    r = await withdraw(client, tok, acct["id"], 50)  # below minimum
    assert r.status_code == 422 and r.json()["error"]["code"] == "amount_out_of_range"


async def test_concurrent_withdrawals_never_overdraw(world, client):
    tok, _, _ = await world.paid_pensioner()  # balance 100,000
    acct = (await link(client, tok)).json()
    results = await asyncio.gather(*[withdraw(client, tok, acct["id"], 30_000_00) for _ in range(6)])
    ok = [r for r in results if r.status_code == 201]
    assert len(ok) == 3  # 3 x 30k fits in 100k; the rest are rejected
    assert all(r.json()["error"]["code"] == "insufficient_funds" for r in results if r.status_code != 201)
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 10_000_00
    assert await ledger_is_balanced()


async def test_async_payout_finalised_by_signed_webhook(world, client, monkeypatch):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    provider = get_payment_provider()

    async def pending(**kw):
        return TransferResult("pending", "TRF_pending1", None)

    monkeypatch.setattr(provider, "transfer", pending)
    tx = (await withdraw(client, tok, acct["id"], 20_000_00)).json()
    assert tx["status"] == "PENDING"

    payload = {"event": "transfer.success", "data": {"reference": tx["reference"], "transfer_code": "TRF_pending1"}}
    raw, sig = SandboxProvider.sign(payload)
    bad = await client.post("/webhooks/payments", content=raw, headers={"x-paystack-signature": "deadbeef"})
    assert bad.status_code == 401
    for _ in range(2):  # provider retries are idempotent
        r = await client.post("/webhooks/payments", content=raw, headers={"x-paystack-signature": sig})
        assert r.status_code == 200
    got = (await client.get(f"/wallet/transactions/{tx['id']}", headers=auth(tok))).json()
    assert got["status"] == "SUCCESS"
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 80_000_00
    assert await ledger_is_balanced()


async def test_frozen_wallet_blocks_withdrawal(world, client):
    tok, pid, pfa = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    r = await client.patch(f"/admin/pensioners/{pid}/status", headers=auth(admin),
                           json={"status": "SUSPENDED", "reason": "Suspected impersonation report"})
    assert r.json()["status"] == "SUSPENDED"
    r = await withdraw(client, tok, acct["id"], 10_000_00)
    assert r.status_code == 422 and r.json()["error"]["code"] == "account_inactive"


async def test_audit_chain_valid_and_tables_append_only(world, client):
    await world.paid_pensioner()
    _, pencom = await world.staff("PENCOM_OFFICIAL")
    v = (await client.get("/admin/audit/verify", headers=auth(pencom))).json()
    assert v["valid"] and v["checked"] > 5
    for sql in ("UPDATE audit_logs SET action='x'", "DELETE FROM audit_logs", "DELETE FROM ledger_entries"):
        async with SessionFactory() as s:
            with pytest.raises(Exception, match="append-only"):
                await s.execute(text(sql))


async def test_ussd_balance(world, client):
    tok, _, _ = await world.paid_pensioner()
    me = (await client.get("/auth/me", headers=auth(tok))).json()
    form = {"sessionId": "s1", "serviceCode": "*347*88#", "phoneNumber": me["phone"], "text": ""}
    h = {"x-ussd-key": "test-ussd-key"}
    assert (await client.post("/ussd", data=form, headers=h)).text.startswith("CON")
    r = await client.post("/ussd", data={**form, "text": f"1*{PIN}"}, headers=h)
    assert r.text == "END Pensa balance: ₦100,000.00"
    assert (await client.post("/ussd", data=form, headers={"x-ussd-key": "nope"})).status_code == 401


async def test_liveness_rejects_bad_frames(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    tok = await world.register(await world.enroll(admin), live=False, with_pin=False)
    ch = (await client.post("/identity/liveness/challenge", headers=auth(tok))).json()
    r = (await client.post("/identity/liveness/verify", headers=auth(tok),
                           json={"challenge_id": ch["challenge_id"], "frames": ["aGVsbG8="]})).json()
    assert r["passed"] is False and r["attempts_left"] == 2


async def test_admin_list_endpoints_are_constant_query(world, client, query_counter):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    for _ in range(15):
        await world.enroll(admin)
    query_counter["n"] = 0
    r = await client.get("/admin/pensioners?limit=50", headers=auth(admin))
    assert len(r.json()["items"]) == 15
    assert query_counter["n"] <= 2  # one SELECT (+ joins) regardless of row count
    query_counter["n"] = 0
    assert (await client.get("/admin/dashboard", headers=auth(admin))).status_code == 200
    assert query_counter["n"] <= 7  # includes the session validity lookup


async def test_successful_transfer_can_be_reversed_once(world, client):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    tx = (await withdraw(client, tok, acct['id'], 20_000_00)).json()
    assert tx['status'] == 'SUCCESS'
    raw, sig = SandboxProvider.sign({'event': 'transfer.reversed', 'data': {
        'reference': tx['reference']}})
    for _ in range(2):
        assert (await client.post('/webhooks/payments', content=raw, headers={'x-paystack-signature': sig})).status_code == 200
    assert (await client.get('/wallet', headers=auth(tok))).json()['balance'] == 100_000_00
    assert (await client.get(f"/wallet/transactions/{tx['id']}", headers=auth(tok))).json()['status'] == 'FAILED'
    assert await ledger_is_balanced()


async def test_concurrent_same_idempotency_key_creates_one_payout(world, client):
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    responses = await asyncio.gather(*[withdraw(client, tok, acct['id'], 20_000_00, key='same-request-key') for _ in range(2)])
    assert all(r.status_code == 201 for r in responses)
    assert responses[0].json()['id'] == responses[1].json()['id']
    assert (await client.get('/wallet', headers=auth(tok))).json()['balance'] == 80_000_00
    assert await ledger_is_balanced()


async def test_ussd_schedule_and_liveness_require_pin(world, client):
    tok, _, _ = await world.paid_pensioner()
    me = (await client.get('/auth/me', headers=auth(tok))).json()
    form = {'sessionId': 's1', 'phoneNumber': me['phone'], 'text': ''}
    headers = {'x-ussd-key': 'test-ussd-key'}
    assert 'Next payment' in (await client.post('/ussd', data=form, headers=headers)).text
    assert 'Enter your 4-digit' in (await client.post('/ussd', data={**form, 'text': '4'}, headers=headers)).text
    assert 'Next scheduled payment:' in (await client.post('/ussd', data={**form, 'text': f'4*{PIN}'}, headers=headers)).text
    assert 'Proof of life valid until' in (await client.post('/ussd', data={**form, 'text': f'5*{PIN}'}, headers=headers)).text


async def test_withdrawal_initiation_enqueues_sms(world, client):
    from sqlalchemy import select
    from app.modules.notifications.models import Channel, Notification
    tok, _, _ = await world.paid_pensioner()
    acct = (await link(client, tok)).json()
    result = await withdraw(client, tok, acct['id'], 20_000_00)
    assert result.status_code == 201
    async with SessionFactory() as session:
        sms = (await session.scalars(select(Notification).where(
            Notification.event == 'payout.initiated', Notification.channel == Channel.SMS))).all()
        assert len(sms) == 1
