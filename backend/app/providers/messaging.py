"""Outbound SMS and push delivery."""
from __future__ import annotations

import logging
from typing import Protocol

import httpx

from app.core.config import settings

log = logging.getLogger("pensa.messaging")


class SmsSender(Protocol):
    async def send(self, phone: str, message: str) -> None: ...


class PushSender(Protocol):
    async def send(self, tokens: list[str], title: str, body: str, data: dict) -> None: ...


class ConsoleSms:
    """Dev SMS gateway: logs messages. Swap for Termii / Africa's Talking in prod."""

    sent: list[tuple[str, str]] = []

    async def send(self, phone: str, message: str) -> None:
        self.sent.append((phone, message))
        log.info("SMS -> %s: %s", phone, message)


class AfricasTalkingSms:
    """Submit SMS to Africa's Talking; acceptance does not prove handset delivery."""
    def __init__(self, username: str, api_key: str, sender_id: str = "", *, transport=None):
        self.username = username
        self.api_key = api_key
        self.sender_id = sender_id
        self.transport = transport
        domain = "api.sandbox.africastalking.com" if username == "sandbox" else "api.africastalking.com"
        self.url = f"https://{domain}/version1/messaging"

    async def send(self, phone: str, message: str) -> None:
        data = {"username": self.username, "to": phone, "message": message, "bulkSMSMode": "1"}
        if self.sender_id:
            data["from"] = self.sender_id
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as client:
            response = await client.post(self.url, data=data, headers={"apiKey": self.api_key, "Accept": "application/json"})
            response.raise_for_status()
            try:
                recipients = response.json()["SMSMessageData"]["Recipients"]
                accepted = len(recipients) == 1 and recipients[0].get("statusCode") == 101
            except (ValueError, KeyError, TypeError):
                accepted = False
            if not accepted:
                raise RuntimeError("SMS provider did not accept the message")


class ExpoPush:
    async def send(self, tokens: list[str], title: str, body: str, data: dict) -> None:
        if not tokens:
            return
        if not settings.push_enabled:
            raise RuntimeError("Push delivery is disabled")
        msgs = [{"to": t, "title": title, "body": body, "data": data, "sound": "default"} for t in tokens]
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(settings.expo_push_url, json=msgs)
            r.raise_for_status()
            try:
                payload = r.json()
                tickets = payload.get("data")
                if isinstance(tickets, dict):
                    tickets = [tickets]
                if payload.get("errors") or not isinstance(tickets, list) or len(tickets) != len(msgs) or any(
                    not isinstance(ticket, dict) or ticket.get("status") != "ok" for ticket in tickets
                ):
                    raise RuntimeError("Expo did not accept all push notifications")
            except ValueError as exc:
                raise RuntimeError("Invalid Expo push response") from exc


sms_sender: SmsSender = (AfricasTalkingSms(settings.africastalking_username,
                         settings.africastalking_api_key.get_secret_value(), settings.africastalking_sender_id)
                         if settings.sms_provider == "africastalking" else ConsoleSms())
push_sender: PushSender = ExpoPush()
