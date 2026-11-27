"""Background workers. In production run these in a dedicated worker process
(`python -m app.cli worker`) and set RUN_BACKGROUND_JOBS=false on API replicas;
all jobs are safe to run concurrently (SKIP LOCKED / unique constraints)."""
from __future__ import annotations

import asyncio
import logging

from app.core.config import settings
from app.db.session import SessionFactory
from app.modules.disbursement.service import DisbursementService
from app.modules.notifications.service import NotificationService
from app.modules.wallet.service import WalletService

log = logging.getLogger("pensa.jobs")


async def dispatch_notifications_once() -> int:
    async with SessionFactory() as s:
        return await NotificationService(s).dispatch_pending()


async def hourly_once() -> None:
    async with SessionFactory() as s:
        runs = await DisbursementService(s).run_scheduled()
        if runs:
            log.info("scheduled disbursement runs executed: %s", runs)
    async with SessionFactory() as s:
        await WalletService(s).reconcile_pending()
    async with SessionFactory() as s:
        await WalletService(s).reconcile_pending_deposits()
    async with SessionFactory() as s:
        await WalletService(s).run_auto_payouts()


async def _loop(fn, interval: int, name: str) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("job %s failed", name)
        await asyncio.sleep(interval)


def start_background_jobs() -> list[asyncio.Task]:
    return [
        asyncio.create_task(_loop(dispatch_notifications_once, settings.dispatcher_interval_seconds, "dispatcher")),
        asyncio.create_task(_loop(hourly_once, settings.scheduler_interval_seconds, "scheduler")),
    ]
