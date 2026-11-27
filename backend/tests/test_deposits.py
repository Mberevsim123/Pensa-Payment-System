import asyncio

from app.providers.payments import SandboxProvider
from tests.conftest import auth
from tests.test_disbursement import ledger_is_balanced


class FakePaystack(SandboxProvider):
    name = 'paystack'
    def __init__(self):
        super().__init__()
        self.evidence = {}
    async def initialize_charge(self, reference, email, amount_kobo):
        self.evidence[reference] = {'reference': reference, 'amount': amount_kobo, 'currency': 'NGN',
                                    'domain': 'test', 'status': 'success'}
        return {'reference': reference, 'authorization_url': 'https://checkout.paystack.com/test123'}
    async def verify_charge(self, reference):
        return self.evidence[reference]


async def test_deposit_only_credits_verified_charge_once(world, client, monkeypatch):
    import app.modules.wallet.service as service
    import app.modules.webhooks.router as webhooks
    token, _, _ = await world.paid_pensioner()
    fake = FakePaystack()
    monkeypatch.setattr(service, 'get_payment_provider', lambda: fake)
    monkeypatch.setattr(webhooks, 'get_payment_provider', lambda: fake)
    headers = {**auth(token), 'Idempotency-Key': 'deposit-test-request'}
    body = {'email': 'test@example.com', 'amount_kobo': 500000}
    first = await client.post('/wallet/deposits', json=body, headers=headers)
    assert first.status_code == 201, first.text
    ref = first.json()['reference']
    assert (await client.post('/wallet/deposits', json=body, headers=headers)).json()['reference'] == ref
    fake.evidence[ref]['amount'] = 1
    assert (await client.post(f'/wallet/deposits/{ref}/verify', headers=auth(token))).status_code == 502
    assert (await client.get('/wallet', headers=auth(token))).json()['balance'] == 10000000
    fake.evidence[ref]['amount'] = 500000
    raw, sig = SandboxProvider.sign({'event': 'charge.success', 'data': {'reference': ref}})
    webhook = client.post('/webhooks/payments', content=raw, headers={'x-paystack-signature': sig})
    verify = client.post(f'/wallet/deposits/{ref}/verify', headers=auth(token))
    result = await asyncio.gather(webhook, verify)
    assert all(r.status_code == 200 for r in result), [r.text for r in result]
    assert (await client.get('/wallet', headers=auth(token))).json()['balance'] == 10500000
    assert await ledger_is_balanced()
