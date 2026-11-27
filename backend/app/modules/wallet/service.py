"""Wallet module services (FR4, FR7): wallet summary & history, linking payout
destinations, and withdrawals (payouts) through the payment provider.

Payout state machine
    PENDING  --provider success-->  SUCCESS   (clearing -> settlement)
    PENDING  --provider failure-->  FAILED    (+ PAYOUT_REVERSAL: clearing -> wallet)
Unknown outcomes (timeouts, 5xx) stay PENDING and are resolved by webhook or
reconciliation; money is never refunded on a guess."""
from __future__ import annotations

import calendar
import hashlib
import logging
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.config import settings
from app.core.deps import RequestCtx
from app.core.errors import BusinessRuleViolation, Conflict, DomainError, NotFound, ProviderError
from app.core.rbac import Principal
from app.core.security import blind_index, encrypt_field, new_reference, utcnow
from app.modules.audit.service import AuditService
from app.modules.identity.models import Pensioner, PensionerStatus, Pfa, User
from app.modules.identity.service import verify_transaction_pin
from app.modules.kyc.policy import has_verified_kyc
from app.modules.ledger.models import (
    Account, AccountKind, AccountStatus, LedgerTransaction, TxStatus, TxType,
)
from app.modules.ledger.service import CREDIT_TYPES_FOR_PENSIONER, LedgerService
from app.modules.wallet import schemas as s
from app.modules.wallet.models import LinkedAccount, LinkedAccountStatus, LinkedAccountType
from app.providers.payments import ResolvedAccount, get_payment_provider

log = logging.getLogger("pensa.wallet")
MAX_LINKED_ACCOUNTS = 3
LAGOS = ZoneInfo("Africa/Lagos")


def tx_out(tx: LedgerTransaction) -> s.TransactionOut:
    return s.TransactionOut(
        id=tx.id, reference=tx.reference, type=tx.type, status=tx.status,
        direction="CREDIT" if tx.type in CREDIT_TYPES_FOR_PENSIONER else "DEBIT", amount=tx.amount,
        currency=tx.currency, description=tx.description, failure_reason=tx.failure_reason,
        created_at=tx.created_at, completed_at=tx.completed_at,
    )


def next_pay_date(pay_day: int, today: date | None = None) -> date:
    today = today or date.today()
    if today.day <= pay_day:
        return today.replace(day=pay_day)
    y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    return date(y, m, min(pay_day, calendar.monthrange(y, m)[1]))


def names_match(account_name: str, first: str, last: str) -> bool:
    """Payout destination must belong to the pensioner: the provider-resolved
    account name must contain both their first name and surname (any order,
    middle names allowed). Blocks payouts to third-party/mule accounts."""
    tokens = {t.strip(".,").lower() for t in account_name.replace(",", " ").split()}
    return last.lower() in tokens and first.lower() in tokens


def _label(acct: LinkedAccount) -> str:
    return f"{acct.institution_name} ••{acct.account_last4}"


class WalletService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.ledger = LedgerService(session)
        self.provider = get_payment_provider()

    async def _pensioner(self, principal: Principal, lock: bool = False) -> Pensioner:
        q = select(Pensioner).where(Pensioner.user_id == principal.user_id)
        p = await self.session.scalar(q.with_for_update(key_share=True) if lock else q)
        if p is None:
            raise NotFound("Pensioner profile not found")
        return p

    # ------------------------------------------------------------ reads (FR7)
    async def summary(self, principal: Principal) -> s.WalletSummaryOut:
        row = (await self.session.execute(
            select(Pensioner, Account, Pfa).join(Account, Account.pensioner_id == Pensioner.id)
            .join(Pfa, Pfa.id == Pensioner.pfa_id).where(Pensioner.user_id == principal.user_id)
        )).first()
        if row is None:
            raise NotFound("Wallet not found")
        p, wallet, pfa = row
        default = await self.session.scalar(select(LinkedAccount).where(
            LinkedAccount.pensioner_id == p.id, LinkedAccount.is_default,
            LinkedAccount.status == LinkedAccountStatus.ACTIVE))
        total_in = await self.session.scalar(
            select(func.coalesce(func.sum(LedgerTransaction.amount), 0)).where(
                LedgerTransaction.pensioner_id == p.id, LedgerTransaction.status == TxStatus.SUCCESS,
                LedgerTransaction.type.in_([TxType.DISBURSEMENT, TxType.OVERRIDE_DISBURSEMENT])))
        recent, _ = await self.ledger.history(p.id, limit=5, cursor=None)
        return s.WalletSummaryOut(
            wallet_id=wallet.id, balance=wallet.balance, currency=wallet.currency, status=wallet.status.value,
            monthly_pension_kobo=p.monthly_pension_kobo, next_payment_date=next_pay_date(pfa.pay_day),
            pfa_name=pfa.name, kyc_status=p.kyc_status.value, liveness_valid_until=p.liveness_valid_until,
            liveness_required=not p.liveness_valid_until or p.liveness_valid_until < utcnow() + timedelta(days=30),
            default_account=s.LinkedAccountOut.model_validate(default) if default else None,
            total_received_kobo=int(total_in or 0), recent=[tx_out(t) for t in recent],
        )

    async def history(self, principal: Principal, *, limit: int, cursor: str | None,
                      types: list[TxType] | None) -> s.TransactionPage:
        p = await self._pensioner(principal)
        rows, nxt = await self.ledger.history(p.id, limit=limit, cursor=cursor, types=types)
        return s.TransactionPage(items=[tx_out(t) for t in rows], next_cursor=nxt)

    async def transaction(self, principal: Principal, tx_id: uuid.UUID) -> s.TransactionOut:
        p = await self._pensioner(principal)
        tx = await self.ledger.get_for_pensioner(tx_id, p.id)
        if tx is None:
            raise NotFound("Transaction not found")
        return tx_out(tx)

    # ------------------------------------------------------------ linked accounts (FR4)
    async def institutions(self) -> list[s.InstitutionOut]:
        return [s.InstitutionOut(code=i.code, name=i.name, type=i.type)
                for i in await self.provider.list_institutions()]

    async def resolve(self, principal: Principal, data: s.ResolveIn) -> s.ResolveOut:
        p = await self._pensioner(principal)
        acct = await self.provider.resolve_account(data.account_number, data.institution_code,
                                                   hint_name=p.full_name)
        return s.ResolveOut(account_name=acct.account_name,
                            name_matches=names_match(acct.account_name, p.first_name, p.last_name))

    async def list_accounts(self, principal: Principal) -> list[s.LinkedAccountOut]:
        p = await self._pensioner(principal)
        rows = await self.session.scalars(select(LinkedAccount).where(
            LinkedAccount.pensioner_id == p.id, LinkedAccount.status == LinkedAccountStatus.ACTIVE)
            .order_by(LinkedAccount.is_default.desc(), LinkedAccount.created_at))
        return [s.LinkedAccountOut.model_validate(r) for r in rows]

    async def link_account(self, principal: Principal, data: s.LinkAccountIn, ctx: RequestCtx) -> s.LinkedAccountOut:
        p = await self._pensioner(principal, lock=True)  # serialises concurrent link attempts
        institutions = {i.code: i for i in await self.provider.list_institutions()}
        inst = institutions.get(data.institution_code)
        if inst is None:
            raise DomainError("Unsupported bank or wallet provider", code="unknown_institution")
        existing = list((await self.session.scalars(select(LinkedAccount).where(
            LinkedAccount.pensioner_id == p.id, LinkedAccount.status == LinkedAccountStatus.ACTIVE))).all())
        acct_hash = blind_index(data.account_number, namespace="acct")
        if any(a.account_number_hash == acct_hash and a.institution_code == inst.code for a in existing):
            raise Conflict("This account is already linked", code="already_linked")
        if len(existing) >= MAX_LINKED_ACCOUNTS:
            raise BusinessRuleViolation(f"You can link at most {MAX_LINKED_ACCOUNTS} accounts",
                                        code="too_many_accounts")

        resolved: ResolvedAccount = await self.provider.resolve_account(
            data.account_number, inst.code, hint_name=p.full_name)
        if not names_match(resolved.account_name, p.first_name, p.last_name):
            await AuditService(self.session).record(
                "wallet.link_rejected_name_mismatch", "pensioner", p.id, actor=principal,
                new={"institution": inst.code, "resolved_name": resolved.account_name}, ip=ctx.ip,
                request_id=ctx.request_id)
            await self.session.commit()
            raise BusinessRuleViolation("The account name does not match your registered name. "
                                        "You can only link an account in your own name.", code="name_mismatch")
        recipient = await self.provider.create_recipient(resolved)

        make_default = data.make_default or not existing
        if make_default:
            await self.session.execute(update(LinkedAccount).where(
                LinkedAccount.pensioner_id == p.id, LinkedAccount.is_default).values(is_default=False))
        acct = LinkedAccount(
            id=uuid.uuid4(), pensioner_id=p.id,
            type=LinkedAccountType.MOBILE_MONEY if inst.type == "MOBILE_MONEY" else LinkedAccountType.BANK,
            provider=self.provider.name, institution_code=inst.code, institution_name=inst.name,
            account_number_encrypted=encrypt_field(data.account_number), account_number_hash=acct_hash,
            account_last4=data.account_number[-4:], account_name=resolved.account_name, recipient_code=recipient,
            is_default=make_default,
        )
        self.session.add(acct)
        await AuditService(self.session).record("wallet.account_linked", "linked_account", acct.id, actor=principal,
                                                new={"institution": inst.name, "last4": acct.account_last4,
                                                     "default": make_default}, ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        await self.session.refresh(acct)
        return s.LinkedAccountOut.model_validate(acct)

    async def update_account(self, principal: Principal, account_id: uuid.UUID, data: s.UpdateLinkedAccountIn,
                             ctx: RequestCtx) -> s.LinkedAccountOut:
        p = await self._pensioner(principal, lock=True)
        acct = await self._own_account(p.id, account_id)
        if data.auto_payout is True and not acct.auto_payout:
            if not data.pin:
                raise DomainError("PIN is required to enable auto-payout", code="pin_required")
            await verify_transaction_pin(self.session, principal.user_id, data.pin)
        if data.is_default:
            await self.session.execute(update(LinkedAccount).where(
                LinkedAccount.pensioner_id == p.id, LinkedAccount.id != acct.id, LinkedAccount.is_default)
                .values(is_default=False, auto_payout=False))
            acct.is_default = True
        if data.auto_payout is not None:
            if data.auto_payout and not acct.is_default:
                raise BusinessRuleViolation("Auto-payout can only be enabled on your default account")
            acct.auto_payout = data.auto_payout
        await AuditService(self.session).record("wallet.account_updated", "linked_account", acct.id,
                                                actor=principal, new=data.model_dump(exclude={"pin"},
                                                                                     exclude_none=True),
                                                ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        await self.session.refresh(acct)
        return s.LinkedAccountOut.model_validate(acct)

    async def remove_account(self, principal: Principal, account_id: uuid.UUID, ctx: RequestCtx) -> None:
        p = await self._pensioner(principal, lock=True)
        acct = await self._own_account(p.id, account_id)
        was_default = acct.is_default
        acct.status, acct.is_default, acct.auto_payout = LinkedAccountStatus.REMOVED, False, False
        await self.session.flush()
        if was_default:  # promote the oldest remaining account so payouts keep a destination
            nxt = await self.session.scalar(select(LinkedAccount).where(
                LinkedAccount.pensioner_id == p.id, LinkedAccount.status == LinkedAccountStatus.ACTIVE)
                .order_by(LinkedAccount.created_at).limit(1))
            if nxt:
                nxt.is_default = True
        await AuditService(self.session).record("wallet.account_removed", "linked_account", acct.id,
                                                actor=principal, ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()

    async def _own_account(self, pensioner_id: uuid.UUID, account_id: uuid.UUID) -> LinkedAccount:
        acct = await self.session.scalar(select(LinkedAccount).where(
            LinkedAccount.id == account_id, LinkedAccount.pensioner_id == pensioner_id,
            LinkedAccount.status == LinkedAccountStatus.ACTIVE).with_for_update(key_share=True))
        if acct is None:
            raise NotFound("Linked account not found")
        return acct

    async def initialize_deposit(self, principal: Principal, data: s.DepositIn, key: str,
                                 ctx: RequestCtx) -> s.DepositOut:
        if self.provider.name != "paystack":
            raise BusinessRuleViolation("Deposits are unavailable", code="deposit_unavailable")
        fingerprint = hashlib.sha256(f"deposit|{data.email.lower()}|{data.amount_kobo}".encode()).hexdigest()
        p = await self._pensioner(principal, lock=True)
        if p.status != PensionerStatus.ACTIVE or not has_verified_kyc(p):
            raise BusinessRuleViolation("Complete identity verification before depositing", code="kyc_required")
        wallet = await self.ledger.wallet_of(p.id)
        if not wallet or wallet.status != AccountStatus.ACTIVE:
            raise BusinessRuleViolation("Wallet is not active", code="account_inactive")
        tx = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.initiated_by == principal.user_id, LedgerTransaction.idempotency_key == key))
        if tx:
            if tx.request_fingerprint != fingerprint:
                raise Conflict("Idempotency-Key was already used for a different request", code="idempotency_mismatch")
            url = tx.meta.get("authorization_url")
            if tx.status == TxStatus.PENDING and not url:
                raise Conflict("Deposit initialization is being resolved; check your history later", code="deposit_pending")
            return s.DepositOut(reference=tx.reference, status=tx.status, authorization_url=url)
        tx = self.ledger.new_tx(type=TxType.DEPOSIT, amount=data.amount_kobo,
                                reference="dep" + uuid.uuid4().hex, status=TxStatus.PENDING,
                                pensioner_id=p.id, pfa_id=p.pfa_id, initiated_by=principal.user_id,
                                idempotency_key=key, request_fingerprint=fingerprint, provider="paystack",
                                description="Wallet deposit")
        self.session.add(tx)
        await self.session.commit()  # reserve the reference before the external call
        try:
            response = await self.provider.initialize_charge(tx.reference, str(data.email), tx.amount)
            url = response.get("authorization_url", "")
            parsed = urlsplit(url)
            if response.get("reference") != tx.reference or parsed.scheme != "https" or parsed.hostname != "checkout.paystack.com" or parsed.username or parsed.password or parsed.port not in (None, 443):
                raise ProviderError("Invalid payment checkout response")
        except BusinessRuleViolation as exc:
            tx.status = TxStatus.FAILED
            tx.completed_at = utcnow()
            tx.failure_reason = "Payment provider rejected initialization"
            await self.session.commit()
            raise exc
        # A webhook can complete the deposit while initialization is in flight.
        tx = await self.session.scalar(select(LedgerTransaction).where(LedgerTransaction.id == tx.id)
            .with_for_update(key_share=True).execution_options(populate_existing=True))
        if tx.status == TxStatus.PENDING:
            tx.meta = {"authorization_url": url}
            await self.session.commit()
            return s.DepositOut(reference=tx.reference, status=tx.status, authorization_url=url)
        await self.session.commit()
        return s.DepositOut(reference=tx.reference, status=tx.status)

    async def verify_own_deposit(self, principal: Principal, reference: str) -> s.DepositOut:
        p = await self._pensioner(principal)
        tx = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.reference == reference, LedgerTransaction.pensioner_id == p.id,
            LedgerTransaction.type == TxType.DEPOSIT))
        if not tx:
            raise NotFound("Deposit not found")
        tx = await self.finalize_deposit(reference)
        return s.DepositOut(reference=tx.reference, status=tx.status)

    async def finalize_deposit(self, reference: str) -> LedgerTransaction:
        if self.provider.name != "paystack":
            raise ProviderError("Payment provider unavailable")
        # Verify against Paystack itself; the redirect and webhook body are not proof of payment.
        evidence = await self.provider.verify_charge(reference)
        tx = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.reference == reference, LedgerTransaction.type == TxType.DEPOSIT,
            LedgerTransaction.provider == "paystack").with_for_update(key_share=True).execution_options(populate_existing=True))
        if not tx:
            raise NotFound("Deposit not found")
        if tx.status != TxStatus.PENDING:
            return tx
        mode = "live" if settings.paystack_secret_key.startswith("sk_live_") else "test"
        if (evidence.get("reference") != reference or evidence.get("currency") != tx.currency or
            type(evidence.get("amount")) is not int or evidence.get("amount") != tx.amount or evidence.get("domain") != mode):
            raise ProviderError("Payment verification did not match the deposit")
        if evidence.get("status") != "success":
            return tx
        wallet = await self.ledger.wallet_of(tx.pensioner_id)
        if not wallet:
            raise ProviderError("Deposit wallet unavailable")
        source = await self.ledger.system_account(AccountKind.EXTERNAL_FUNDING)
        await self.ledger.post(tx, [(source.id, -tx.amount), (wallet.id, tx.amount)])
        tx.status = TxStatus.SUCCESS
        tx.completed_at = utcnow()
        tx.meta = {}  # checkout link is no longer needed
        await AuditService(self.session).record("deposit.completed", "transaction", tx.id,
                                                new={"amount": tx.amount, "reference": tx.reference})
        from app.modules.notifications.service import NotificationService, naira
        user_id = await self.session.scalar(select(Pensioner.user_id).where(Pensioner.id == tx.pensioner_id))
        await NotificationService(self.session).enqueue([{"user_id": user_id, "event": "deposit.completed",
            "title": "Deposit received", "body": f"{naira(tx.amount)} was credited to your Pensa wallet.",
            "data": {"reference": tx.reference}}])
        await self.session.commit()
        return tx

    async def resolve_transfer_recipient(self, principal: Principal, raw_phone: str) -> s.TransferRecipientOut:
        sender = await self._pensioner(principal)
        if sender.status != PensionerStatus.ACTIVE or not has_verified_kyc(sender):
            raise BusinessRuleViolation("Complete identity verification before transferring", code="kyc_required")
        try:
            phone = s.TransferIn.normalized_phone(raw_phone)
        except ValueError:
            raise DomainError("Enter a valid Nigerian mobile number", code="invalid_phone")
        recipient = await self.session.scalar(select(Pensioner).join(User, User.id == Pensioner.user_id).where(
            User.phone == phone, User.is_active.is_(True)))
        if not recipient or recipient.id == sender.id or recipient.status != PensionerStatus.ACTIVE or not has_verified_kyc(recipient):
            raise BusinessRuleViolation("Recipient is unavailable", code="recipient_unavailable")
        if not await self.ledger.wallet_of(recipient.id):
            raise BusinessRuleViolation("Recipient is unavailable", code="recipient_unavailable")
        return s.TransferRecipientOut(id=recipient.id, name=recipient.full_name)

    async def transfer_to_user(self, principal: Principal, data: s.TransferIn, idempotency_key: str,
                               ctx: RequestCtx) -> s.TransactionOut:
        try:
            phone = s.TransferIn.normalized_phone(data.phone)
        except ValueError:
            raise DomainError("Enter a valid Nigerian mobile number", code="invalid_phone")
        fingerprint = hashlib.sha256(f"transfer|{phone}|{data.recipient_id}|{data.amount_kobo}".encode()).hexdigest()

        async def previous():
            row = await self.session.scalar(select(LedgerTransaction).where(
                LedgerTransaction.initiated_by == principal.user_id,
                LedgerTransaction.idempotency_key == idempotency_key))
            if row and row.request_fingerprint != fingerprint:
                raise Conflict("Idempotency-Key was already used for a different request", code="idempotency_mismatch")
            return row

        prior = await previous()
        if prior:
            return tx_out(prior)
        if not settings.min_payout_kobo <= data.amount_kobo <= settings.max_payout_kobo:
            raise BusinessRuleViolation("Amount is outside the permitted transfer range", code="amount_out_of_range")
        await verify_transaction_pin(self.session, principal.user_id, data.pin)
        sender = await self._pensioner(principal, lock=True)
        prior = await previous()
        if prior:
            return tx_out(prior)
        receiver = await self.session.scalar(select(Pensioner).join(User, User.id == Pensioner.user_id).where(
            User.phone == phone, User.is_active.is_(True), Pensioner.id == data.recipient_id))
        if not receiver or receiver.id == sender.id:
            raise BusinessRuleViolation("Recipient is unavailable", code="recipient_unavailable")
        if sender.status != PensionerStatus.ACTIVE or receiver.status != PensionerStatus.ACTIVE:
            raise BusinessRuleViolation("Account is not active", code="account_inactive")
        if not has_verified_kyc(sender) or not has_verified_kyc(receiver):
            raise BusinessRuleViolation("Both accounts must complete identity verification", code="kyc_required")
        day_start = datetime.now(LAGOS).replace(hour=0, minute=0, second=0, microsecond=0)
        spent = await self.session.scalar(select(func.coalesce(func.sum(LedgerTransaction.amount), 0)).where(
            LedgerTransaction.pensioner_id == sender.id,
            LedgerTransaction.type.in_([TxType.PAYOUT, TxType.TRANSFER_OUT]),
            LedgerTransaction.status.in_([TxStatus.PENDING, TxStatus.SUCCESS]),
            LedgerTransaction.created_at >= day_start))
        if spent + data.amount_kobo > settings.daily_payout_limit_kobo:
            raise BusinessRuleViolation("Daily transfer limit exceeded", code="daily_limit_exceeded")
        source = await self.ledger.wallet_of(sender.id)
        target = await self.ledger.wallet_of(receiver.id)
        if not source or not target:
            raise BusinessRuleViolation("Recipient is unavailable", code="recipient_unavailable")
        clearing = await self.ledger.system_account(AccountKind.PAYOUT_CLEARING)
        locked = await self.ledger.lock_accounts([source.id, target.id, clearing.id])
        if locked[source.id].status != AccountStatus.ACTIVE or locked[target.id].status != AccountStatus.ACTIVE:
            raise BusinessRuleViolation("Wallet is not active", code="account_inactive")
        # Each history entry has its own balanced posting; both commit atomically.
        reference = new_reference("wtx")
        debit = self.ledger.new_tx(type=TxType.TRANSFER_OUT, amount=data.amount_kobo, reference=reference,
                                   pensioner_id=sender.id, pfa_id=sender.pfa_id, initiated_by=principal.user_id,
                                   idempotency_key=idempotency_key, request_fingerprint=fingerprint,
                                   description="Transfer to Pensa account")
        credit = self.ledger.new_tx(type=TxType.TRANSFER_IN, amount=data.amount_kobo,
                                    reference=new_reference("wcr"), pensioner_id=receiver.id, pfa_id=receiver.pfa_id,
                                    related_transaction_id=debit.id, description="Transfer from Pensa account")
        self.ledger.apply_locked(debit, [(source.id, -data.amount_kobo), (clearing.id, data.amount_kobo)], locked)
        self.ledger.apply_locked(credit, [(clearing.id, -data.amount_kobo), (target.id, data.amount_kobo)], locked)
        from app.modules.notifications.service import NotificationService, naira
        await NotificationService(self.session).enqueue([{
            "user_id": receiver.user_id, "event": "transfer.received", "title": "Pensa transfer received",
            "body": f"{naira(data.amount_kobo)} was credited to your Pensa wallet.",
            "data": {"reference": credit.reference},
        }])
        await AuditService(self.session).record("wallet.transfer", "transaction", debit.id, actor=principal,
            new={"recipient_pensioner_id": str(receiver.id), "amount": data.amount_kobo},
            ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return tx_out(debit)

    # ------------------------------------------------------------ payouts
    async def withdraw(self, principal: Principal, data: s.WithdrawIn, idempotency_key: str,
                       ctx: RequestCtx) -> s.TransactionOut:
        fingerprint = hashlib.sha256(
            f"{data.linked_account_id}|{data.amount_kobo}".encode()).hexdigest()
        existing = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.initiated_by == principal.user_id,
            LedgerTransaction.idempotency_key == idempotency_key))
        if existing:
            if existing.request_fingerprint != fingerprint:
                raise Conflict("Idempotency-Key was already used for a different request", code="idempotency_mismatch")
            return tx_out(existing)

        if not settings.min_payout_kobo <= data.amount_kobo <= settings.max_payout_kobo:
            raise BusinessRuleViolation(
                f"Amount must be between ₦{settings.min_payout_kobo // 100:,} and ₦{settings.max_payout_kobo // 100:,}",
                code="amount_out_of_range")
        await verify_transaction_pin(self.session, principal.user_id, data.pin)
        p = await self._pensioner(principal, lock=True)  # serialises this pensioner's payouts (daily limit)
        # A concurrent request may have created the transaction while this request waited for the lock.
        existing = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.initiated_by == principal.user_id,
            LedgerTransaction.idempotency_key == idempotency_key))
        if existing:
            if existing.request_fingerprint != fingerprint:
                raise Conflict("Idempotency-Key was already used for a different request", code="idempotency_mismatch")
            return tx_out(existing)
        if p.status != PensionerStatus.ACTIVE:
            raise BusinessRuleViolation("Your account is not active", code="account_inactive")
        acct = await self._own_account(p.id, data.linked_account_id)
        tx = await self._initiate_payout(p, acct, data.amount_kobo, initiated_by=principal.user_id,
                                         idempotency_key=idempotency_key, fingerprint=fingerprint,
                                         narration=data.narration, principal=principal, ctx=ctx)
        return tx_out(await self._submit_to_provider(tx, acct))

    async def _initiate_payout(self, p: Pensioner, acct: LinkedAccount, amount: int, *, initiated_by: uuid.UUID,
                               idempotency_key: str | None, fingerprint: str | None, narration: str | None,
                               principal: Principal | None, ctx: RequestCtx | None) -> LedgerTransaction:
        if acct.provider != self.provider.name:
            raise BusinessRuleViolation("Please remove and relink this account for the current payment provider", code="payment_provider_changed")
        if not has_verified_kyc(p):
            raise BusinessRuleViolation("Complete identity verification before withdrawing", code="kyc_required")
        day_start = datetime.now(LAGOS).replace(hour=0, minute=0, second=0, microsecond=0)
        spent_today = await self.session.scalar(select(func.coalesce(func.sum(LedgerTransaction.amount), 0)).where(
            LedgerTransaction.pensioner_id == p.id, LedgerTransaction.type.in_([TxType.PAYOUT, TxType.TRANSFER_OUT]),
            LedgerTransaction.status.in_([TxStatus.PENDING, TxStatus.SUCCESS]),
            LedgerTransaction.created_at >= day_start))
        if spent_today + amount > settings.daily_payout_limit_kobo:
            raise BusinessRuleViolation("Daily withdrawal limit exceeded", code="daily_limit_exceeded")

        wallet = await self.ledger.wallet_of(p.id)
        clearing = await self.ledger.system_account(AccountKind.PAYOUT_CLEARING)
        tx = self.ledger.new_tx(
            type=TxType.PAYOUT, amount=amount, reference=new_reference("pout"), status=TxStatus.PENDING,
            pensioner_id=p.id, pfa_id=p.pfa_id, initiated_by=initiated_by, idempotency_key=idempotency_key,
            request_fingerprint=fingerprint, linked_account_id=acct.id, provider=acct.provider,
            description=narration or f"Withdrawal to {_label(acct)}",
        )
        await self.ledger.post(tx, [(wallet.id, -amount), (clearing.id, amount)])
        await AuditService(self.session).record(
            "payout.initiated", "transaction", tx.id, actor=principal,
            new={"amount": amount, "destination": _label(acct), "auto": principal is None},
            ip=ctx.ip if ctx else None, request_id=ctx.request_id if ctx else None)
        await events.publish(self.session, [events.PayoutInitiated(p.user_id, amount, tx.reference, _label(acct))])
        await self.session.commit()  # money is safely in clearing before we talk to the provider
        return tx

    async def _submit_to_provider(self, tx: LedgerTransaction, acct: LinkedAccount) -> LedgerTransaction:
        try:
            result = await self.provider.transfer(amount_kobo=tx.amount, recipient_code=acct.recipient_code,
                                                  reference=tx.reference, reason=tx.description or "Pension payout")
        except BusinessRuleViolation as e:  # definitive rejection by provider
            return await self.finalize_payout(tx.reference, "failed", None, e.message)
        except Exception as e:  # outcome unknown -> leave PENDING for webhook/reconciliation
            log.warning("payout %s outcome unknown: %s", tx.reference, e)
            return tx
        if result.status == "pending":
            await self.session.execute(update(LedgerTransaction).where(LedgerTransaction.id == tx.id)
                                       .values(provider_reference=result.provider_reference))
            await self.session.commit()
            await self.session.refresh(tx)
            return tx
        return await self.finalize_payout(tx.reference, result.status, result.provider_reference, result.message)

    async def finalize_payout(self, reference: str, status: str, provider_reference: str | None,
                              reason: str | None) -> LedgerTransaction:
        """Idempotent: safe to call from the sync path, webhooks and reconciliation."""
        tx = await self.session.scalar(select(LedgerTransaction).where(
            LedgerTransaction.reference == reference, LedgerTransaction.type == TxType.PAYOUT).with_for_update(key_share=True)
            .execution_options(populate_existing=True))
        if tx is None:
            raise NotFound("Payout not found")
        if status == "pending" or tx.status == TxStatus.FAILED:
            return tx
        if tx.status == TxStatus.SUCCESS and status != "reversed":
            return tx
        clearing = await self.ledger.system_account(AccountKind.PAYOUT_CLEARING)
        acct = await self.session.get(LinkedAccount, tx.linked_account_id)
        user_id = await self.session.scalar(select(Pensioner.user_id).where(Pensioner.id == tx.pensioner_id))
        now = utcnow()
        if provider_reference:
            tx.provider_reference = provider_reference
        if status == "success":
            settlement = await self.ledger.system_account(AccountKind.EXTERNAL_SETTLEMENT)
            locked = await self.ledger.lock_accounts([clearing.id, settlement.id])
            self.ledger.apply_locked(tx, [(clearing.id, -tx.amount), (settlement.id, tx.amount)], locked)
            tx.status, tx.completed_at = TxStatus.SUCCESS, now
        else:
            wallet = await self.ledger.wallet_of(tx.pensioner_id)
            reversal = self.ledger.new_tx(
                type=TxType.PAYOUT_REVERSAL, amount=tx.amount, reference=f"rvsl_{tx.id.hex}",
                pensioner_id=tx.pensioner_id, pfa_id=tx.pfa_id, related_transaction_id=tx.id,
                linked_account_id=tx.linked_account_id, description=f"Refund: {tx.description}",
            )
            # Refund must land even on a frozen wallet (credits are always allowed).
            source = (await self.ledger.system_account(AccountKind.EXTERNAL_SETTLEMENT)
                      if tx.status == TxStatus.SUCCESS else clearing)
            await self.ledger.post(reversal, [(source.id, -tx.amount), (wallet.id, tx.amount)])
            tx.status, tx.completed_at, tx.failure_reason = TxStatus.FAILED, now, (reason or "Transfer failed")[:500]
        await AuditService(self.session).record(f"payout.{tx.status.value.lower()}", "transaction", tx.id,
                                                new={"provider_reference": tx.provider_reference, "reason": reason})
        await events.publish(self.session, [events.PayoutSettled(
            user_id, tx.amount, tx.reference, _label(acct) if acct else "your account",
            tx.status == TxStatus.SUCCESS, reason)])
        await self.session.commit()
        return tx

    # ------------------------------------------------------------ background jobs
    async def reconcile_pending_deposits(self, older_than_minutes: int = 10, batch: int = 100) -> int:
        if self.provider.name != "paystack":
            return 0
        cutoff = utcnow() - timedelta(minutes=older_than_minutes)
        refs = (await self.session.scalars(select(LedgerTransaction.reference).where(
            LedgerTransaction.type == TxType.DEPOSIT, LedgerTransaction.provider == "paystack",
            LedgerTransaction.status == TxStatus.PENDING, LedgerTransaction.created_at < cutoff).limit(batch))).all()
        for ref in refs:
            try:
                await self.finalize_deposit(ref)
            except Exception as exc:
                await self.session.rollback()
                log.warning("deposit reconciliation %s failed: %s", ref, type(exc).__name__)
        return len(refs)

    async def reconcile_pending(self, older_than_minutes: int = 10, batch: int = 100) -> int:
        cutoff = utcnow() - timedelta(minutes=older_than_minutes)
        refs = (await self.session.scalars(select(LedgerTransaction.reference).where(
            LedgerTransaction.type == TxType.PAYOUT, LedgerTransaction.status == TxStatus.PENDING,
            LedgerTransaction.provider == self.provider.name, LedgerTransaction.created_at < cutoff).limit(batch))).all()
        for ref in refs:
            try:
                r = await self.provider.verify_transfer(ref)
                await self.finalize_payout(ref, r.status, r.provider_reference, r.message)
            except Exception as e:
                await self.session.rollback()
                log.warning("reconcile %s failed: %s", ref, e)
        return len(refs)

    async def run_auto_payouts(self, batch: int = 200) -> int:
        """Sweeps wallet balances to the default account for pensioners who opted
        in. One query finds candidates; each payout runs in its own transaction."""
        rows = (await self.session.execute(
            select(Pensioner, LinkedAccount, Account.balance)
            .join(LinkedAccount, and_(LinkedAccount.pensioner_id == Pensioner.id, LinkedAccount.auto_payout,
                                      LinkedAccount.is_default, LinkedAccount.status == LinkedAccountStatus.ACTIVE))
            .join(Account, Account.pensioner_id == Pensioner.id)
            .where(Account.balance >= settings.min_payout_kobo, Account.status == AccountStatus.ACTIVE,
                   Pensioner.status == PensionerStatus.ACTIVE)
            .limit(batch))).all()
        # Rollback expires ORM instances; retain scalar candidate IDs so one
        # ineligible wallet cannot crash this sweep or the next iteration.
        candidates = [(p.id, acct.id, balance) for p, acct, balance in rows]
        done = 0
        for pensioner_id, account_id, balance in candidates:
            try:
                # Recheck under the same pensioner lock used by consent revocation.
                p = await self.session.scalar(select(Pensioner).where(Pensioner.id == pensioner_id)
                                               .with_for_update(key_share=True).execution_options(populate_existing=True))
                if p is None or p.status != PensionerStatus.ACTIVE:
                    raise BusinessRuleViolation("Pension record is not active")
                acct = await self._own_account(p.id, account_id)
                if not acct.auto_payout or not acct.is_default:
                    await self.session.rollback()
                    continue
                amount = min(balance, settings.max_payout_kobo)
                tx = await self._initiate_payout(p, acct, amount, initiated_by=p.user_id, idempotency_key=None,
                                                 fingerprint=None, narration="Auto-payout", principal=None, ctx=None)
                await self._submit_to_provider(tx, acct)
                done += 1
            except Exception as e:
                await self.session.rollback()
                log.warning("auto-payout for %s skipped: %s", pensioner_id, getattr(e, "code", type(e).__name__))
        return done
