"""Disbursement module (FR5, FR10).

Monthly run lifecycle
    create (maker) -> PENDING_APPROVAL -> approve (checker != maker) -> APPROVED
    -> execute -> PROCESSING -> COMPLETED | COMPLETED_WITH_ERRORS
Scheduled runs (pay day reached) are created APPROVED by the system and
executed automatically.

Double-payment protection is layered:
  1. unique (pfa_id, period) on runs,
  2. unique (pensioner_id, period) on items,
  3. deterministic ledger reference per item (dsb_<item-id>) which is unique,
  4. items move PENDING -> PAID inside the same DB transaction as the money.

Execution is chunked: per chunk, one query claims items (SKIP LOCKED), one
query locks pool + wallets, entries and transactions are bulk-flushed, and the
chunk commits. A crash mid-run is resumable by executing again."""
from __future__ import annotations

import calendar
import logging
import uuid
from collections import Counter
from datetime import date, datetime

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.config import settings
from app.core.deps import RequestCtx
from app.core.errors import BusinessRuleViolation, Conflict, Forbidden, NotFound
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rbac import Principal
from app.core.security import utcnow
from app.modules.audit.service import AuditService
from app.modules.disbursement import schemas as s
from app.modules.disbursement.models import (
    DisbursementItem, DisbursementRun, ItemStatus, OverrideRequest, OverrideStatus, RunStatus, RunTrigger,
    SkipReason,
)
from app.modules.identity.models import Pensioner, PensionerStatus, Pfa, Role
from app.modules.kyc.policy import has_verified_kyc
from app.modules.ledger.models import Account, AccountStatus, TxType
from app.modules.ledger.service import LedgerService

log = logging.getLogger("pensa.disbursement")


def eligibility(p: Pensioner, wallet: Account | None, now: datetime) -> SkipReason | None:
    """Single source of truth for 'should this person be paid?' (anti-ghost rules)."""
    if p.status != PensionerStatus.ACTIVE:
        return SkipReason.PENSIONER_INACTIVE
    if p.user_id is None:
        return SkipReason.NOT_REGISTERED
    if not has_verified_kyc(p):
        return SkipReason.KYC_NOT_VERIFIED
    if p.liveness_valid_until is None or p.liveness_valid_until < now:
        return SkipReason.LIVENESS_EXPIRED
    if wallet is None or wallet.status != AccountStatus.ACTIVE:
        return SkipReason.WALLET_UNAVAILABLE
    return None


def period_pay_date(period: str, pay_day: int) -> date:
    y, m = map(int, period.split("-"))
    return date(y, m, min(pay_day, calendar.monthrange(y, m)[1]))


class DisbursementService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.ledger = LedgerService(session)
        self.audit = AuditService(session)

    # ------------------------------------------------------------ runs
    async def create_run(self, principal: Principal | None, pfa_id: uuid.UUID, period: str, *,
                         trigger: RunTrigger = RunTrigger.MANUAL, ctx: RequestCtx | None = None) -> DisbursementRun:
        if principal:
            principal.ensure_pfa_access(pfa_id)
        pfa = await self.session.scalar(select(Pfa).where(Pfa.id == pfa_id).with_for_update(key_share=True))
        if pfa is None or not pfa.is_active:
            raise NotFound("PFA not found")
        if await self.session.scalar(select(DisbursementRun.id).where(
                DisbursementRun.pfa_id == pfa_id, DisbursementRun.period == period,
                DisbursementRun.status != RunStatus.CANCELLED)):
            raise Conflict(f"A disbursement run for {period} already exists", code="run_exists")

        run = DisbursementRun(
            id=uuid.uuid4(), pfa_id=pfa_id, period=period, scheduled_date=period_pay_date(period, pfa.pay_day),
            trigger=trigger, created_by=principal.user_id if principal else None,
            status=RunStatus.APPROVED if trigger == RunTrigger.SCHEDULED else RunStatus.PENDING_APPROVAL,
            approved_at=utcnow() if trigger == RunTrigger.SCHEDULED else None,
        )
        self.session.add(run)
        await self.session.flush()

        # One set-based read of every pensioner + wallet in the PFA (no N+1).
        rows = (await self.session.execute(
            select(Pensioner, Account).outerjoin(Account, Account.pensioner_id == Pensioner.id)
            .where(Pensioner.pfa_id == pfa_id, Pensioner.status != PensionerStatus.DECEASED)
        )).all()
        now, items = utcnow(), []
        for p, wallet in rows:
            reason = eligibility(p, wallet, now)
            items.append({"id": uuid.uuid4(), "run_id": run.id, "pensioner_id": p.id, "period": period,
                          "amount": p.monthly_pension_kobo,
                          "status": (ItemStatus.SKIPPED if reason else ItemStatus.PENDING).value,
                          "reason": reason.value if reason else None})
        inserted = 0
        for i in range(0, len(items), 2000):  # bulk insert; already-paid pensioners for this period are ignored
            res = await self.session.execute(
                pg_insert(DisbursementItem).values(items[i:i + 2000])
                .on_conflict_do_nothing(index_elements=["pensioner_id", "period"])
                .returning(DisbursementItem.id))
            inserted += len(res.all())
        await self._refresh_counters(run)
        await self.audit.record("disbursement.run_created", "disbursement_run", run.id, actor=principal,
                                new={"period": period, "trigger": trigger.value, "eligible": run.eligible_count,
                                     "skipped": run.skipped_count, "total": run.total_amount},
                                ip=ctx.ip if ctx else None, request_id=ctx.request_id if ctx else None)
        await self.session.commit()
        return run

    async def _refresh_counters(self, run: DisbursementRun) -> None:
        stats = (await self.session.execute(
            select(DisbursementItem.status, func.count(), func.coalesce(func.sum(DisbursementItem.amount), 0))
            .where(DisbursementItem.run_id == run.id).group_by(DisbursementItem.status))).all()
        by = {st: (c, amt) for st, c, amt in stats}
        g = lambda st: by.get(st, (0, 0))  # noqa: E731
        run.eligible_count = g(ItemStatus.PENDING)[0] + g(ItemStatus.PAID)[0] + g(ItemStatus.FAILED)[0]
        run.skipped_count = g(ItemStatus.SKIPPED)[0]
        run.paid_count, run.paid_amount = g(ItemStatus.PAID)
        run.failed_count = g(ItemStatus.FAILED)[0]
        run.total_amount = g(ItemStatus.PENDING)[1] + g(ItemStatus.PAID)[1] + g(ItemStatus.FAILED)[1]

    async def _locked_run(self, run_id: uuid.UUID) -> DisbursementRun:
        run = await self.session.scalar(select(DisbursementRun).where(DisbursementRun.id == run_id)
                                        .with_for_update(key_share=True).execution_options(populate_existing=True))
        if run is None:
            raise NotFound("Disbursement run not found")
        return run

    async def approve_run(self, principal: Principal, run_id: uuid.UUID, ctx: RequestCtx) -> DisbursementRun:
        run = await self._locked_run(run_id)
        principal.ensure_pfa_access(run.pfa_id)
        if run.status != RunStatus.PENDING_APPROVAL:
            raise BusinessRuleViolation(f"Run is {run.status.value}, not awaiting approval", code="invalid_state")
        if run.created_by == principal.user_id:
            raise Forbidden("Maker-checker: you cannot approve a run you created", code="maker_checker")
        run.status, run.approved_by, run.approved_at = RunStatus.APPROVED, principal.user_id, utcnow()
        await self.audit.record("disbursement.run_approved", "disbursement_run", run.id, actor=principal,
                                old={"status": "PENDING_APPROVAL"}, new={"status": "APPROVED"},
                                ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return run

    async def cancel_run(self, principal: Principal, run_id: uuid.UUID, ctx: RequestCtx) -> DisbursementRun:
        run = await self._locked_run(run_id)
        principal.ensure_pfa_access(run.pfa_id)
        if run.status not in (RunStatus.PENDING_APPROVAL, RunStatus.APPROVED):
            raise BusinessRuleViolation("Only runs that have not started can be cancelled", code="invalid_state")
        await self.session.execute(delete(DisbursementItem).where(DisbursementItem.run_id == run.id))
        old = run.status
        run.status = RunStatus.CANCELLED
        await self.audit.record("disbursement.run_cancelled", "disbursement_run", run.id, actor=principal,
                                old={"status": old}, new={"status": "CANCELLED"}, ip=ctx.ip,
                                request_id=ctx.request_id)
        await self.session.commit()
        return run

    async def execute_run(self, principal: Principal | None, run_id: uuid.UUID,
                          ctx: RequestCtx | None = None) -> DisbursementRun:
        run = await self._locked_run(run_id)
        if principal:
            principal.ensure_pfa_access(run.pfa_id)
        if run.status not in (RunStatus.APPROVED, RunStatus.PROCESSING):
            raise BusinessRuleViolation(f"Run is {run.status.value}; it must be approved first", code="invalid_state")
        if run.scheduled_date > date.today() and principal is not None and principal.role != Role.SYSTEM_ADMIN \
                and settings.environment == "production":
            raise BusinessRuleViolation("Run cannot be executed before its scheduled date", code="too_early")
        run.status = RunStatus.PROCESSING
        run.started_at = run.started_at or utcnow()
        await self.audit.record("disbursement.run_started", "disbursement_run", run.id, actor=principal,
                                ip=ctx.ip if ctx else None, request_id=ctx.request_id if ctx else None)
        await self.session.commit()

        pool = await self.ledger.pool_for(run.pfa_id)
        await self.session.commit()
        while await self._execute_chunk(run.id, pool.id):
            pass

        run = await self._locked_run(run_id)
        await self._refresh_counters(run)
        run.status = RunStatus.COMPLETED if run.failed_count == 0 else RunStatus.COMPLETED_WITH_ERRORS
        run.completed_at = utcnow()
        await self.audit.record("disbursement.run_completed", "disbursement_run", run.id, actor=principal, new={
            "status": run.status.value, "paid": run.paid_count, "paid_amount": run.paid_amount,
            "failed": run.failed_count, "skipped": run.skipped_count})
        await self.session.commit()
        return run

    async def _execute_chunk(self, run_id: uuid.UUID, pool_id: uuid.UUID) -> bool:
        size = settings.disbursement_chunk_size
        rows = (await self.session.execute(
            select(DisbursementItem, Pensioner, Account)
            .join(Pensioner, Pensioner.id == DisbursementItem.pensioner_id)
            .outerjoin(Account, Account.pensioner_id == Pensioner.id)
            .where(DisbursementItem.run_id == run_id, DisbursementItem.status == ItemStatus.PENDING)
            .order_by(DisbursementItem.id).limit(size)
            .with_for_update(of=DisbursementItem, skip_locked=True, key_share=True)
        )).all()
        if not rows:
            return False
        # Serialize the pay-time KYC check with consent revocation, in one
        # ordered batch instead of adding a query for each pensioner.
        (await self.session.scalars(select(Pensioner).where(Pensioner.id.in_([p.id for _, p, _ in rows]))
                                    .order_by(Pensioner.id).with_for_update(key_share=True)
                                    .execution_options(populate_existing=True))).all()
        locked = await self.ledger.lock_accounts([pool_id] + [w.id for _, _, w in rows if w is not None])
        pool, now, credited = locked[pool_id], utcnow(), []
        for item, p, wallet in rows:
            reason = eligibility(p, locked.get(wallet.id) if wallet else None, now)  # re-checked at pay time
            if reason:
                item.status, item.reason = ItemStatus.SKIPPED, reason
                continue
            if pool.balance < item.amount:
                item.status, item.reason = ItemStatus.FAILED, SkipReason.INSUFFICIENT_POOL_FUNDS
                continue
            tx = self.ledger.new_tx(type=TxType.DISBURSEMENT, amount=item.amount, reference=f"dsb_{item.id.hex}",
                                    pensioner_id=p.id, pfa_id=p.pfa_id,
                                    description=f"Monthly pension · {item.period}", meta={"run_id": str(run_id)})
            self.ledger.apply_locked(tx, [(pool_id, -item.amount), (wallet.id, item.amount)], locked)
            item.status, item.transaction_id, item.reason = ItemStatus.PAID, tx.id, None
            credited.append(events.PensionCredited(p.user_id, item.amount, tx.reference, item.period, "monthly"))
        await self.session.flush()
        await events.publish(self.session, credited)
        await self.session.commit()
        log.info("run %s chunk: %s", run_id, Counter(i.status.value for i, _, _ in rows))
        return True

    async def run_scheduled(self, today: date | None = None) -> list[uuid.UUID]:
        """FR5: on/after each PFA's pay day, create + execute that month's run once."""
        today = today or date.today()
        period = today.strftime("%Y-%m")
        due = (await self.session.scalars(
            select(Pfa.id).where(Pfa.is_active, Pfa.pay_day <= today.day, ~select(DisbursementRun.id).where(
                DisbursementRun.pfa_id == Pfa.id, DisbursementRun.period == period,
                DisbursementRun.status != RunStatus.CANCELLED).exists()))).all()
        done = []
        for pfa_id in due:
            try:
                run = await self.create_run(None, pfa_id, period, trigger=RunTrigger.SCHEDULED)
                await self.execute_run(None, run.id)
                done.append(run.id)
            except Exception:
                await self.session.rollback()
                log.exception("scheduled run failed for PFA %s", pfa_id)
        return done

    # ------------------------------------------------------------ reads
    async def list_runs(self, principal: Principal, *, status: RunStatus | None, limit: int) -> list[DisbursementRun]:
        q = select(DisbursementRun).order_by(DisbursementRun.created_at.desc()).limit(limit)
        if principal.pfa_scope:
            q = q.where(DisbursementRun.pfa_id == principal.pfa_scope)
        if status:
            q = q.where(DisbursementRun.status == status)
        return list((await self.session.scalars(q)).all())

    async def get_run(self, principal: Principal, run_id: uuid.UUID) -> DisbursementRun:
        run = await self.session.get(DisbursementRun, run_id)
        if run is None:
            raise NotFound("Disbursement run not found")
        principal.ensure_pfa_access(run.pfa_id)
        return run

    async def run_items(self, principal: Principal, run_id: uuid.UUID, *, statuses: list[ItemStatus] | None,
                        limit: int, cursor: str | None) -> s.RunItemPage:
        await self.get_run(principal, run_id)
        q = (select(DisbursementItem, Pensioner.first_name, Pensioner.last_name, Pensioner.rsa_pin)
             .join(Pensioner, Pensioner.id == DisbursementItem.pensioner_id)
             .where(DisbursementItem.run_id == run_id)
             .order_by(DisbursementItem.created_at.desc(), DisbursementItem.id.desc()).limit(limit + 1))
        if statuses:
            q = q.where(DisbursementItem.status.in_(statuses))
        if cursor:
            ts, rid = decode_cursor(cursor)
            q = q.where(tuple_(DisbursementItem.created_at, DisbursementItem.id) < tuple_(ts, rid))
        rows = (await self.session.execute(q)).all()
        nxt = encode_cursor(rows[limit - 1][0].created_at, rows[limit - 1][0].id) if len(rows) > limit else None
        return s.RunItemPage(next_cursor=nxt, items=[s.RunItemOut(
            id=i.id, pensioner_id=i.pensioner_id, pensioner_name=f"{fn} {ln}", rsa_pin=pin, amount=i.amount,
            status=i.status, reason=i.reason, transaction_id=i.transaction_id) for i, fn, ln, pin in rows[:limit]])

    # ------------------------------------------------------------ overrides: two-level maker-checker (FR10)
    async def create_override(self, principal: Principal, data: s.OverrideCreateIn, ctx: RequestCtx) -> OverrideRequest:
        p = await self.session.get(Pensioner, data.pensioner_id)
        if p is None:
            raise NotFound("Pensioner not found")
        principal.ensure_pfa_access(p.pfa_id)
        if p.status != PensionerStatus.ACTIVE or p.user_id is None:
            raise BusinessRuleViolation("Pensioner must be active and registered", code="pensioner_ineligible")
        if not has_verified_kyc(p):
            raise BusinessRuleViolation("Pensioner identity must be verified", code="kyc_required")
        if data.amount_kobo > p.monthly_pension_kobo * 12:
            raise BusinessRuleViolation("Override cannot exceed 12 months of pension", code="override_too_large")
        ovr = OverrideRequest(id=uuid.uuid4(), pfa_id=p.pfa_id, pensioner_id=p.id, amount=data.amount_kobo,
                              reason=data.reason, maker_id=principal.user_id)
        self.session.add(ovr)
        await self.audit.record("override.created", "override_request", ovr.id, actor=principal,
                                new={"pensioner_id": p.id, "amount": data.amount_kobo, "reason": data.reason},
                                ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return ovr

    async def decide_override(self, principal: Principal, override_id: uuid.UUID, data: s.OverrideDecisionIn,
                              ctx: RequestCtx) -> OverrideRequest:
        ovr = await self.session.scalar(select(OverrideRequest).where(OverrideRequest.id == override_id)
                                        .with_for_update(key_share=True))
        if ovr is None:
            raise NotFound("Override request not found")
        principal.ensure_pfa_access(ovr.pfa_id)
        if principal.user_id in (ovr.maker_id, ovr.l1_checker_id):
            raise Forbidden("Maker-checker: each approval level needs a different person", code="maker_checker")
        if ovr.status == OverrideStatus.PENDING_L1:
            if principal.role != Role.PFA_ADMIN:
                raise Forbidden("Level-1 approval must come from a PFA administrator")
        elif ovr.status == OverrideStatus.PENDING_L2:
            if principal.role != Role.PENCOM_OFFICIAL:
                raise Forbidden("Level-2 approval must come from a PenCom official")
        else:
            raise BusinessRuleViolation(f"Override is already {ovr.status.value}", code="invalid_state")

        old, now = ovr.status, utcnow()
        if not data.approve:
            ovr.status, ovr.rejected_by, ovr.rejection_reason = OverrideStatus.REJECTED, principal.user_id, data.comment
        elif ovr.status == OverrideStatus.PENDING_L1:
            ovr.status, ovr.l1_checker_id, ovr.l1_decided_at = OverrideStatus.PENDING_L2, principal.user_id, now
        else:
            ovr.l2_checker_id, ovr.l2_decided_at = principal.user_id, now
            await self._execute_override(ovr)
        await self.audit.record("override.approved" if data.approve else "override.rejected", "override_request",
                                ovr.id, actor=principal, old={"status": old},
                                new={"status": ovr.status, "comment": data.comment}, ip=ctx.ip,
                                request_id=ctx.request_id)
        await self.session.commit()
        return ovr

    async def _execute_override(self, ovr: OverrideRequest) -> None:
        p = await self.session.scalar(select(Pensioner).where(Pensioner.id == ovr.pensioner_id)
                                      .with_for_update(key_share=True).execution_options(populate_existing=True))
        if not has_verified_kyc(p):
            raise BusinessRuleViolation("Pensioner identity must be verified", code="kyc_required")
        wallet = await self.ledger.wallet_of(p.id)
        pool = await self.ledger.pool_for(ovr.pfa_id)
        if wallet is None or wallet.status != AccountStatus.ACTIVE or p.status != PensionerStatus.ACTIVE:
            raise BusinessRuleViolation("Pensioner wallet is not available", code="wallet_unavailable")
        tx = self.ledger.new_tx(type=TxType.OVERRIDE_DISBURSEMENT, amount=ovr.amount, reference=f"ovr_{ovr.id.hex}",
                                pensioner_id=p.id, pfa_id=p.pfa_id, description="Pension adjustment",
                                meta={"override_id": str(ovr.id)})
        await self.ledger.post(tx, [(pool.id, -ovr.amount), (wallet.id, ovr.amount)])  # raises if pool is short
        ovr.status, ovr.transaction_id = OverrideStatus.EXECUTED, tx.id
        await events.publish(self.session, [events.PensionCredited(p.user_id, ovr.amount, tx.reference, None,
                                                                   "override")])

    async def list_overrides(self, principal: Principal, *, status: OverrideStatus | None,
                             limit: int) -> list[s.OverrideOut]:
        q = (select(OverrideRequest, Pensioner.first_name, Pensioner.last_name)
             .join(Pensioner, Pensioner.id == OverrideRequest.pensioner_id)
             .order_by(OverrideRequest.created_at.desc()).limit(limit))
        if principal.pfa_scope:
            q = q.where(OverrideRequest.pfa_id == principal.pfa_scope)
        if status:
            q = q.where(OverrideRequest.status == status)
        return [s.OverrideOut.model_validate(o).model_copy(update={"pensioner_name": f"{fn} {ln}"})
                for o, fn, ln in (await self.session.execute(q)).all()]

