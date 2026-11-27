import hashlib
import hmac
import time

import httpx
import pytest

from app.core.errors import ProviderError
from app.providers.payments import PaystackProvider, ResolvedAccount


async def test_paystack_transfer_contract_and_status():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={'status': True, 'data': {'status': 'pending', 'transfer_code': 'TRF_123'}})
    provider = PaystackProvider('sk_test_fake', 'https://api.paystack.co')
    await provider._client.aclose()
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url='https://api.paystack.co')
    result = await provider.transfer(amount_kobo=12300, recipient_code='RCP_123', reference='pout_123', reason='Pension')
    assert result.status == 'pending' and result.provider_reference == 'TRF_123'
    assert requests[0].url.path == '/transfer' and b'12300' in requests[0].content
    await provider._client.aclose()


def test_paystack_modern_and_legacy_signatures():
    provider = PaystackProvider('sk_test_fake', 'https://api.paystack.co')
    raw = b'{"event":"transfer.success"}'
    timestamp = str(int(time.time()))
    secret = 'whsec_test'
    digest = hmac.new(secret.encode(), timestamp.encode() + b'.' + raw, hashlib.sha512).hexdigest()
    assert provider.verify_signed_webhook(raw, f't={timestamp},v1=whk_test:{digest}', secret)
    assert not provider.verify_signed_webhook(raw + b' ', f't={timestamp},v1=whk_test:{digest}', secret)
    assert not provider.verify_signed_webhook(raw, f't=1,v1=whk_test:{digest}', secret)
    legacy = hmac.new(b'sk_test_fake', raw, hashlib.sha512).hexdigest()
    assert provider.verify_webhook(raw, legacy)
    assert provider.parse_webhook({'event':'transfer.reversed','data':{'reference':'pout_123'}}).status == 'reversed'


async def test_rate_limit_does_not_count_as_definitive_failure():
    provider = PaystackProvider('sk_test_fake', 'https://api.paystack.co')
    await provider._client.aclose()
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(429)), base_url='https://api.paystack.co')
    with pytest.raises(ProviderError):
        await provider.transfer(amount_kobo=10000, recipient_code='RCP_123', reference='pout_123', reason='Pension')
    await provider._client.aclose()


def test_production_requires_live_paystack_key():
    from pydantic import ValidationError
    from app.core.config import Settings
    common = dict(_env_file=None, environment='production', identity_provider='dojah',
                  dojah_environment='production', dojah_app_id='test', dojah_secret_key='test',
                  redis_url='redis://localhost', sms_provider='africastalking',
                  africastalking_username='live-user', africastalking_api_key='test-key')
    with pytest.raises(ValidationError):
        Settings(**common, payment_provider='sandbox')
    with pytest.raises(ValidationError):
        Settings(**common, payment_provider='paystack', paystack_secret_key='sk_test_123')
    assert Settings(**common, payment_provider='paystack', paystack_secret_key='sk_live_123')
