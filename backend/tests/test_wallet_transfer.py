import asyncio
from tests.conftest import PIN, auth
from tests.test_disbursement import ledger_is_balanced


async def test_wallet_transfer_balanced_and_idempotent(world, client):
    sender, _, _ = await world.paid_pensioner()
    pfa = await world.pfa("PFA2")
    _, admin = await world.staff('PFA_ADMIN', pfa)
    receiver = await world.register(await world.enroll(admin))
    phone = (await client.get('/auth/me', headers=auth(receiver))).json()['phone']
    lookup = await client.post('/wallet/transfer-recipient', json={'phone': phone}, headers=auth(sender))
    assert lookup.status_code == 200
    body = {'phone': phone, 'recipient_id': lookup.json()['id'], 'amount_kobo': 1000000, 'pin': PIN}
    headers = {**auth(sender), 'Idempotency-Key': 'wallet-transfer-test'}
    responses = await asyncio.gather(*[client.post('/wallet/transfers', json=body, headers=headers) for _ in range(2)])
    assert [r.status_code for r in responses] == [201, 201], [r.text for r in responses]
    assert responses[0].json()['id'] == responses[1].json()['id']
    assert (await client.get('/wallet', headers=auth(sender))).json()['balance'] == 9000000
    assert (await client.get('/wallet', headers=auth(receiver))).json()['balance'] == 1000000
    history = (await client.get('/wallet/transactions', headers=auth(receiver))).json()['items']
    assert history[0]['type'] == 'TRANSFER_IN' and history[0]['direction'] == 'CREDIT'
    assert await ledger_is_balanced()


async def test_wallet_transfer_rejects_unverified_recipient(world, client):
    sender, _, _ = await world.paid_pensioner()
    pfa = await world.pfa("PFA2")
    _, admin = await world.staff('PFA_ADMIN', pfa)
    record = await world.enroll(admin)
    receiver = await world.register(record, verified=False)
    phone = (await client.get('/auth/me', headers=auth(receiver))).json()['phone']
    r = await client.post('/wallet/transfers', json={'phone': phone, 'recipient_id': record['id'], 'amount_kobo': 10000, 'pin': PIN},
                          headers={**auth(sender), 'Idempotency-Key': 'transfer-unverified'})
    assert r.status_code == 422 and r.json()['error']['code'] == 'kyc_required'


async def test_transfer_rejects_mismatched_retry_and_recipient_change(world, client):
    sender, _, _ = await world.paid_pensioner()
    pfa = await world.pfa('PFA2')
    _, admin = await world.staff('PFA_ADMIN', pfa)
    receiver = await world.register(await world.enroll(admin))
    phone = (await client.get('/auth/me', headers=auth(receiver))).json()['phone']
    lookup = (await client.post('/wallet/transfer-recipient', json={'phone': phone}, headers=auth(sender))).json()
    body = {'phone': phone, 'recipient_id': lookup['id'], 'amount_kobo': 10000, 'pin': PIN}
    headers = {**auth(sender), 'Idempotency-Key': 'transfer-key-test'}
    assert (await client.post('/wallet/transfers', json=body, headers=headers)).status_code == 201
    conflict = await client.post('/wallet/transfers', json={**body, 'amount_kobo': 20000}, headers=headers)
    assert conflict.status_code == 409
    mismatch = await client.post('/wallet/transfers', json={**body, 'phone': '08031112222'},
                                 headers={**auth(sender), 'Idempotency-Key': 'other-transfer-key'})
    assert mismatch.status_code == 422 and mismatch.json()['error']['code'] == 'recipient_unavailable'
    assert (await client.get('/wallet', headers=auth(receiver))).json()['balance'] == 10000
