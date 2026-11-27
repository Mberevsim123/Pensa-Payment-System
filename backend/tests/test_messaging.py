import httpx
import pytest

from app.providers.messaging import AfricasTalkingSms, ExpoPush
from app.core.config import settings


async def test_africastalking_sms_request_and_acceptance():
    def handler(request):
        assert request.url.host == 'api.sandbox.africastalking.com'
        assert request.headers['apiKey'] == 'fake-key'
        assert b'username=sandbox' in request.content and b'message=Hello' in request.content
        return httpx.Response(200, json={'SMSMessageData': {'Recipients': [{'statusCode': 101}]}})
    sender = AfricasTalkingSms('sandbox', 'fake-key', transport=httpx.MockTransport(handler))
    await sender.send('+2348031234567', 'Hello')


async def test_africastalking_rejection_is_not_delivery():
    sender = AfricasTalkingSms('sandbox', 'fake-key', transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={'SMSMessageData': {'Recipients': [{'statusCode': 403}]}})))
    with pytest.raises(RuntimeError):
        await sender.send('+2348031234567', 'Hello')


async def test_disabled_push_does_not_claim_delivery(monkeypatch):
    monkeypatch.setattr(settings, 'push_enabled', False)
    with pytest.raises(RuntimeError, match='disabled'):
        await ExpoPush().send(['ExpoPushToken[test]'], 'Title', 'Body', {})


async def test_expo_rejected_ticket_is_not_marked_accepted(monkeypatch):
    monkeypatch.setattr(settings, 'push_enabled', True)
    original = httpx.AsyncClient
    def client_factory(**kwargs):
        return original(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={'data': [{'status': 'error', 'message': 'Invalid token'}]})), **kwargs)
    monkeypatch.setattr(httpx, 'AsyncClient', client_factory)
    with pytest.raises(RuntimeError, match='did not accept'):
        await ExpoPush().send(['ExpoPushToken[test]'], 'Title', 'Body', {})
