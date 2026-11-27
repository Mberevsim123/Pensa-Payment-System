"""Notification service: inbox queries, push-token registry, outbox dispatcher,
and the event handlers that turn domain events into alerts (FR6)."""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import func, insert, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.pagination import decode_cursor, encode_cursor
from app.core.security import utcnow
from app.modules.identity.models import User
from app.modules.notifications.models import Channel, DeliveryStatus, Notification, PushToken
from app.providers.messaging import push_sender, sms_sender

log = logging.getLogger("pensa.notifications")
MAX_ATTEMPTS = 5


def naira(kobo: int) -> str:
    return f"₦{kobo / 100:,.2f}"


class NotificationService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def enqueue(self, items: Sequence[dict], channels: Sequence[Channel] = (Channel.IN_APP, Channel.PUSH,
                                                                                  Channel.SMS)) -> None:
        """items: {user_id, event, title, body, data?}. One bulk INSERT for all rows."""
        rows = []
        for it in items:
            for ch in channels:
                rows.append({
                    "id": uuid.uuid4(), "user_id": it["user_id"], "channel": ch, "event": it["event"],
                    "title": it["title"], "body": it["body"], "data": it.get("data", {}),
                    "status": DeliveryStatus.SENT if ch == Channel.IN_APP else DeliveryStatus.PENDING,
                })
        if rows:
            await self.session.execute(insert(Notification), rows)

    # ------------------------------------------------------------ inbox
    async def inbox(self, user_id: uuid.UUID, *, limit: int, cursor: str | None):
        q = (select(Notification).where(Notification.user_id == user_id, Notification.channel == Channel.IN_APP)
             .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1))
        if cursor:
            ts, rid = decode_cursor(cursor)
            q = q.where(tuple_(Notification.created_at, Notification.id) < tuple_(ts, rid))
        rows = list((await self.session.scalars(q)).all())
        nxt = encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
        unread = await self.session.scalar(
            select(func.count()).select_from(Notification).where(
                Notification.user_id == user_id, Notification.channel == Channel.IN_APP,
                Notification.read_at.is_(None))
        )
        return rows[:limit], nxt, unread or 0

    async def mark_read(self, user_id: uuid.UUID, ids: list[uuid.UUID] | None) -> int:
        q = update(Notification).where(Notification.user_id == user_id, Notification.channel == Channel.IN_APP,
                                       Notification.read_at.is_(None)).values(read_at=utcnow())
        if ids:
            q = q.where(Notification.id.in_(ids))
        res = await self.session.execute(q)
        await self.session.commit()
        return res.rowcount or 0

    async def register_push_token(self, user_id: uuid.UUID, token: str, platform: str) -> None:
        stmt = pg_insert(PushToken).values(id=uuid.uuid4(), user_id=user_id, token=token, platform=platform)
        await self.session.execute(stmt.on_conflict_do_update(index_elements=["token"],
                                                              set_={"user_id": user_id, "platform": platform}))
        await self.session.commit()

    # ------------------------------------------------------------ outbox dispatcher
    async def dispatch_pending(self, batch: int = 200) -> int:
        """Claims pending SMS/PUSH rows with SKIP LOCKED (safe with many workers),
        fetches phones and push tokens in two set-based queries, then sends."""
        rows = list((await self.session.scalars(
            select(Notification)
            .where(Notification.status == DeliveryStatus.PENDING,
                   Notification.channel.in_([Channel.SMS, Channel.PUSH]))
            .order_by(Notification.created_at).limit(batch).with_for_update(skip_locked=True, key_share=True)
        )).all())
        if not rows:
            return 0
        user_ids = {r.user_id for r in rows}
        phones = dict((await self.session.execute(
            select(User.id, User.phone).where(User.id.in_(user_ids)))).all())
        tokens: dict[uuid.UUID, list[str]] = defaultdict(list)
        for uid, tok in (await self.session.execute(
                select(PushToken.user_id, PushToken.token).where(PushToken.user_id.in_(user_ids)))).all():
            tokens[uid].append(tok)

        now = utcnow()
        for n in rows:
            n.attempts += 1
            try:
                if n.channel == Channel.SMS:
                    await sms_sender.send(phones[n.user_id], f"{n.title}: {n.body}")
                    n.status = DeliveryStatus.SENT
                else:
                    if not tokens.get(n.user_id):
                        n.status = DeliveryStatus.SKIPPED
                    else:
                        await push_sender.send(tokens[n.user_id], n.title, n.body, n.data)
                        n.status = DeliveryStatus.SENT
                n.sent_at = now
            except Exception as e:  # provider failure: retry later, give up after MAX_ATTEMPTS
                log.warning("delivery failed for %s: %s", n.id, e)
                n.last_error = str(e)[:500]
                if n.attempts >= MAX_ATTEMPTS:
                    n.status = DeliveryStatus.FAILED
        await self.session.commit()
        return len(rows)


# ------------------------------------------------------------------ event handlers (FR6)
@events.subscribe(events.PensionCredited)
async def _on_credited(session: AsyncSession, evs: Sequence[events.PensionCredited]) -> None:
    await NotificationService(session).enqueue([{
        "user_id": e.user_id, "event": "pension.credited",
        "title": "Pension received",
        "body": (f"{naira(e.amount)} pension for {e.period} has been credited to your Pensa wallet."
                 if e.kind == "monthly" else f"{naira(e.amount)} has been credited to your Pensa wallet."),
        "data": {"reference": e.reference, "amount": e.amount},
    } for e in evs])


@events.subscribe(events.PayoutInitiated)
async def _on_payout_initiated(session: AsyncSession, evs: Sequence[events.PayoutInitiated]) -> None:
    await NotificationService(session).enqueue([{
        "user_id": e.user_id, "event": "payout.initiated", "title": "Withdrawal initiated",
        "body": f"Sending {naira(e.amount)} to {e.destination}.", "data": {"reference": e.reference},
    } for e in evs])


@events.subscribe(events.PayoutSettled)
async def _on_payout_settled(session: AsyncSession, evs: Sequence[events.PayoutSettled]) -> None:
    await NotificationService(session).enqueue([{
        "user_id": e.user_id,
        "event": "payout.completed" if e.success else "payout.failed",
        "title": "Withdrawal successful" if e.success else "Withdrawal failed — funds returned",
        "body": (f"{naira(e.amount)} has been sent to {e.destination}." if e.success else
                 f"We could not send {naira(e.amount)} to {e.destination}. The money is back in your wallet."),
        "data": {"reference": e.reference},
    } for e in evs])


@events.subscribe(events.LivenessVerified)
async def _on_liveness(session: AsyncSession, evs: Sequence[events.LivenessVerified]) -> None:
    await NotificationService(session).enqueue([{
        "user_id": e.user_id, "event": "liveness.verified", "title": "Proof of life confirmed",
        "body": f"Your verification is valid until {e.valid_until}. Your pension will keep flowing.",
    } for e in evs], channels=(Channel.IN_APP, Channel.PUSH))


@events.subscribe(events.AccountStatusChanged)
async def _on_status(session: AsyncSession, evs: Sequence[events.AccountStatusChanged]) -> None:
    await NotificationService(session).enqueue([{
        "user_id": e.user_id, "event": "account.status", "title": "Account status updated",
        "body": f"Your pension account is now {e.status.lower()}. Contact your PFA for help.",
    } for e in evs])
