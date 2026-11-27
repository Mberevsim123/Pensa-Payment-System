"""Admin module (FR8): monitoring dashboard, exception/flagged-account reports,
PFA pool funding, PFA and staff management. Every figure is computed with
set-based aggregate queries (FILTER clauses), never per-row loops."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import RequestCtx
from app.core.errors import BusinessRuleViolation, Conflict, NotFound
from app.core.rbac import Principal
from app.core.security import hash_secret, new_reference, utcnow
from app.modules.audit.service import AuditService
from app.modules.disbursement.models import DisbursementRun, OverrideRequest, OverrideStatus
from app.modules.identity import schemas as ids
from app.modules.identity.models import AuthSession, KycStatus, Pensioner, PensionerStatus, Pfa, Role, User
from app.modules.ledger.models import Account, AccountKind, LedgerTransaction, TxStatus, TxType
from app.modules.ledger.service import LedgerService

LAGOS = ZoneInfo("Africa/Lagos")


class FundPoolIn(BaseModel):
    amount_kobo: int = Field(gt=0, le=1_000_000_000_000_00)
    external_reference: str = Field(min_length=6, max_length=100, description="Bank/settlement reference")
    narration: str | None = Field(None, max_length=200)


class FlaggedOut(BaseModel):
    pensioner_id: uuid.UUID
    name: str
    rsa_pin: str
    pfa_id: uuid.UUID
    status: str
    kyc_status: str
    liveness_valid_until: datetime | None
    failed_payouts_30d: int
    flags: list[str]


class AdminService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.ledger = LedgerService(session)
        self.audit = AuditService(session)

    def _scope(self, principal: Principal, col):
        return col == principal.pfa_scope if principal.pfa_scope else true()

    async def dashboard(self, principal: Principal) -> dict:
        now = utcnow()
        month_start = datetime.now(LAGOS).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        period = month_start.strftime("%Y-%m")
        P = Pensioner
        pens = (await self.session.execute(select(
            func.count(),
            func.count().filter(P.status == PensionerStatus.ACTIVE),
            func.count().filter(P.status == PensionerStatus.SUSPENDED),
            func.count().filter(P.status == PensionerStatus.DECEASED),
            func.count().filter(P.kyc_status == KycStatus.VERIFIED),
            func.count().filter(and_(P.user_id.is_not(None), P.status == PensionerStatus.ACTIVE,
                                     or_(P.liveness_valid_until.is_(None), P.liveness_valid_until < now))),
            func.count().filter(P.liveness_valid_until.between(now, now + timedelta(days=30))),
            func.coalesce(func.sum(P.monthly_pension_kobo).filter(P.status == PensionerStatus.ACTIVE), 0),
        ).where(self._scope(principal, P.pfa_id)))).one()

        T = LedgerTransaction
        money = (await self.session.execute(select(
            func.coalesce(func.sum(T.amount).filter(and_(
                T.type.in_([TxType.DISBURSEMENT, TxType.OVERRIDE_DISBURSEMENT]), T.status == TxStatus.SUCCESS,
                T.created_at >= month_start)), 0),
            func.count().filter(and_(T.type == TxType.PAYOUT, T.created_at >= month_start)),
            func.coalesce(func.sum(T.amount).filter(and_(T.type == TxType.PAYOUT, T.status == TxStatus.SUCCESS,
                                                         T.created_at >= month_start)), 0),
            func.count().filter(and_(T.type == TxType.PAYOUT, T.status == TxStatus.PENDING)),
            func.count().filter(and_(T.type == TxType.PAYOUT, T.status == TxStatus.FAILED,
                                     T.created_at >= now - timedelta(days=30))),
        ).where(self._scope(principal, T.pfa_id)))).one()

        pool_balance = await self.session.scalar(select(func.coalesce(func.sum(Account.balance), 0)).where(
            Account.kind == AccountKind.PFA_POOL, self._scope(principal, Account.pfa_id)))
        wallets_balance = await self.session.scalar(
            select(func.coalesce(func.sum(Account.balance), 0)).join(Pensioner, Pensioner.id == Account.pensioner_id)
            .where(self._scope(principal, Pensioner.pfa_id)))
        runs = (await self.session.scalars(select(DisbursementRun).where(
            self._scope(principal, DisbursementRun.pfa_id)).order_by(DisbursementRun.created_at.desc()).limit(5))).all()
        pending_overrides = await self.session.scalar(select(func.count()).select_from(OverrideRequest).where(
            OverrideRequest.status.in_([OverrideStatus.PENDING_L1, OverrideStatus.PENDING_L2]),
            self._scope(principal, OverrideRequest.pfa_id)))
        return {
            "period": period,
            "pensioners": {"total": pens[0], "active": pens[1], "suspended": pens[2], "deceased": pens[3],
                           "kyc_verified": pens[4], "liveness_overdue": pens[5], "liveness_due_30d": pens[6],
                           "monthly_liability_kobo": int(pens[7])},
            "money": {"disbursed_this_month_kobo": int(money[0]), "payouts_this_month": money[1],
                      "payouts_this_month_kobo": int(money[2]), "payouts_pending": money[3],
                      "payouts_failed_30d": money[4], "pool_balance_kobo": int(pool_balance or 0),
                      "wallets_balance_kobo": int(wallets_balance or 0)},
            "pending_overrides": pending_overrides or 0,
            "recent_runs": [{"id": r.id, "pfa_id": r.pfa_id, "period": r.period, "status": r.status.value,
                             "paid_count": r.paid_count, "failed_count": r.failed_count,
                             "skipped_count": r.skipped_count, "paid_amount": r.paid_amount,
                             "total_amount": r.total_amount} for r in runs],
        }

    async def flagged(self, principal: Principal, limit: int = 100) -> list[FlaggedOut]:
        now = utcnow()
        failed = (select(LedgerTransaction.pensioner_id.label("pid"), func.count().label("n"))
                  .where(LedgerTransaction.type == TxType.PAYOUT, LedgerTransaction.status == TxStatus.FAILED,
                         LedgerTransaction.created_at >= now - timedelta(days=30))
                  .group_by(LedgerTransaction.pensioner_id).subquery())
        P = Pensioner
        liveness_overdue = and_(P.user_id.is_not(None), P.status == PensionerStatus.ACTIVE,
                                or_(P.liveness_valid_until.is_(None), P.liveness_valid_until < now))
        q = (select(P, func.coalesce(failed.c.n, 0))
             .outerjoin(failed, failed.c.pid == P.id)
             .where(self._scope(principal, P.pfa_id), or_(
                 liveness_overdue, P.kyc_status == KycStatus.REJECTED, P.status == PensionerStatus.SUSPENDED,
                 failed.c.n >= 2))
             .order_by(case((P.status == PensionerStatus.SUSPENDED, 0), else_=1), P.last_name).limit(limit))
        out = []
        for p, nfail in (await self.session.execute(q)).all():
            flags = []
            if p.status == PensionerStatus.SUSPENDED:
                flags.append("SUSPENDED")
            if p.kyc_status == KycStatus.REJECTED:
                flags.append("KYC_REJECTED")
            if p.user_id and p.status == PensionerStatus.ACTIVE and (
                    not p.liveness_valid_until or p.liveness_valid_until < now):
                flags.append("LIVENESS_OVERDUE")
            if nfail >= 2:
                flags.append("REPEATED_PAYOUT_FAILURES")
            out.append(FlaggedOut(pensioner_id=p.id, name=p.full_name, rsa_pin=p.rsa_pin, pfa_id=p.pfa_id,
                                  status=p.status.value, kyc_status=p.kyc_status.value,
                                  liveness_valid_until=p.liveness_valid_until, failed_payouts_30d=nfail, flags=flags))
        return out

    # ------------------------------------------------------------ pool funding
    async def fund_pool(self, principal: Principal, pfa_id: uuid.UUID, data: FundPoolIn, ctx: RequestCtx) -> dict:
        if settings.is_production:
            raise BusinessRuleViolation("Manual pool funding is disabled until external funding can be verified", code="funding_verification_required")
        if not await self.session.get(Pfa, pfa_id):
            raise NotFound("PFA not found")
        dup = await self.session.scalar(select(LedgerTransaction.id).where(
            LedgerTransaction.provider == "bank_transfer",
            LedgerTransaction.provider_reference == data.external_reference))
        if dup:
            raise Conflict("This funding reference has already been recorded", code="duplicate_funding")
        pool = await self.ledger.pool_for(pfa_id)
        source = await self.ledger.system_account(AccountKind.EXTERNAL_FUNDING)
        tx = self.ledger.new_tx(type=TxType.POOL_FUNDING, amount=data.amount_kobo, reference=new_reference("fund"),
                                pfa_id=pfa_id, initiated_by=principal.user_id, provider="bank_transfer",
                                provider_reference=data.external_reference,
                                description=data.narration or "Pool funding")
        await self.ledger.post(tx, [(source.id, -data.amount_kobo), (pool.id, data.amount_kobo)])
        await self.audit.record("pool.funded", "account", pool.id, actor=principal,
                                new={"amount": data.amount_kobo, "external_reference": data.external_reference},
                                ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return {"transaction_id": tx.id, "reference": tx.reference, "pool_balance_kobo": pool.balance}

    async def pool(self, principal: Principal, pfa_id: uuid.UUID) -> dict:
        principal.ensure_pfa_access(pfa_id)
        pool = await self.ledger.pool_for(pfa_id)
        await self.session.commit()
        return {"pfa_id": pfa_id, "account_id": pool.id, "balance_kobo": pool.balance, "currency": pool.currency}

    # ------------------------------------------------------------ PFAs & staff
    async def create_pfa(self, principal: Principal, data: ids.PfaIn, ctx: RequestCtx) -> Pfa:
        pfa = Pfa(id=uuid.uuid4(), code=data.code, name=data.name, pay_day=data.pay_day)
        self.session.add(pfa)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("PFA code already exists")
        await self.ledger.pool_for(pfa.id)
        await self.audit.record("pfa.created", "pfa", pfa.id, actor=principal, new=data.model_dump(), ip=ctx.ip,
                                request_id=ctx.request_id)
        await self.session.commit()
        return pfa

    async def list_pfas(self, principal: Principal) -> list[Pfa]:
        q = select(Pfa).order_by(Pfa.name)
        if principal.pfa_scope:
            q = q.where(Pfa.id == principal.pfa_scope)
        return list((await self.session.scalars(q)).all())

    async def create_staff(self, principal: Principal, data: ids.StaffCreateIn, ctx: RequestCtx) -> User:
        role = Role(data.role)
        if role == Role.PFA_ADMIN and not data.pfa_id:
            raise BusinessRuleViolation("PFA administrators must belong to a PFA", code="pfa_required")
        user = User(id=uuid.uuid4(), full_name=data.full_name, email=data.email, phone=data.phone,
                    password_hash=hash_secret(data.password), role=role,
                    pfa_id=data.pfa_id if role == Role.PFA_ADMIN else None)
        self.session.add(user)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("Email or phone already in use", code="contact_in_use")
        await self.audit.record("staff.created", "user", user.id, actor=principal,
                                new={"role": role.value, "email": data.email, "pfa_id": data.pfa_id},
                                ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return user

    async def list_staff(self) -> list[User]:
        return list((await self.session.scalars(
            select(User).where(User.role != Role.PENSIONER).order_by(User.created_at.desc()))).all())

    async def set_staff_active(self, principal: Principal, user_id: uuid.UUID, active: bool, ctx: RequestCtx) -> User:
        user = await self.session.get(User, user_id, with_for_update={"key_share": True})
        if user is None or user.role == Role.PENSIONER:
            raise NotFound("Staff user not found")
        if user.id == principal.user_id:
            raise BusinessRuleViolation("You cannot deactivate yourself")
        user.is_active = active
        if not active:  # kill refresh tokens immediately
            await self.session.execute(update(AuthSession).where(
                AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
        await self.audit.record("staff.activated" if active else "staff.deactivated", "user", user.id,
                                actor=principal, ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return user
