"""In-process domain event bus. Producers publish events without knowing who
listens (low coupling); handlers run inside the producer's DB transaction so
side effects such as notification rows commit atomically with the change.

Handlers receive *lists* of events of one type so they can bulk-insert."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

Handler = Callable[[AsyncSession, Sequence[Any]], Awaitable[None]]
_handlers: dict[type, list[Handler]] = defaultdict(list)


def subscribe(event_type: type):
    def deco(fn: Handler) -> Handler:
        _handlers[event_type].append(fn)
        return fn

    return deco


async def publish(session: AsyncSession, events: Sequence[Any]) -> None:
    by_type: dict[type, list[Any]] = defaultdict(list)
    for e in events:
        by_type[type(e)].append(e)
    for etype, batch in by_type.items():
        for h in _handlers.get(etype, []):
            await h(session, batch)


# ------------------------------------------------------------------ shared event contracts
@dataclass(frozen=True, slots=True)
class PensionCredited:
    user_id: Any
    amount: int
    reference: str
    period: str | None
    kind: str  # "monthly" | "override"


@dataclass(frozen=True, slots=True)
class PayoutInitiated:
    user_id: Any
    amount: int
    reference: str
    destination: str


@dataclass(frozen=True, slots=True)
class PayoutSettled:
    user_id: Any
    amount: int
    reference: str
    destination: str
    success: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class LivenessVerified:
    user_id: Any
    valid_until: str


@dataclass(frozen=True, slots=True)
class AccountStatusChanged:
    user_id: Any
    status: str
