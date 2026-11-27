"""Ledger engine. The only code allowed to change account balances.

Concurrency model: accounts touched by a posting are locked with
SELECT ... FOR UPDATE in ascending id order (deadlock-free), balances are
recomputed in memory, and the CHECK (balance >= 0) constraint is the last
line of defence if application logic is ever wrong."""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import and_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import BusinessRuleViolation, InsufficientFunds
from app.core.security import utcnow
from app.core.pagination import decode_cursor, encode_cursor
from app.modules.ledger.models import (
    SYSTEM_KINDS, Account, AccountKind, AccountStatus, LedgerEntry, LedgerTransaction, TxStatus, TxType,
)

Leg = tuple[uuid.UUID, int]  # (account_id, signed amount: +credit / -debit)

CREDIT_TYPES_FOR_PENSIONER = {TxType.DISBURSEMENT, TxType.OVERRIDE_DISBURSEMENT, TxType.PAYOUT_REVERSAL, TxType.TRANSFER_IN, TxType.DEPOSIT}


class LedgerService:
    def __init__(self, session: AsyncSession):
        self.session = session

    # ------------------------------------------------------------ accounts
    async def ensure_system_accounts(self, currency: str = settings.currency) -> None:
        rows = [{"id": uuid.uuid4(), "kind": k.value, "currency": currency, "balance": 0,
                 "status": AccountStatus.ACTIVE.value} for k in SYSTEM_KINDS]
        await self.session.execute(pg_insert(Account).values(rows).on_conflict_do_nothing())

    async def system_account(self, kind: AccountKind, currency: str = settings.currency) -> Account:
        acc = await self.session.scalar(select(Account).where(Account.kind == kind, Account.currency == currency))
        if acc is None:
            await self.ensure_system_accounts(currency)
            acc = await self.session.scalar(select(Account).where(Account.kind == kind, Account.currency == currency))
        return acc

    async def pool_for(self, pfa_id: uuid.UUID, currency: str = settings.currency) -> Account:
        await self.session.execute(
            pg_insert(Account).values(id=uuid.uuid4(), kind=AccountKind.PFA_POOL.value, pfa_id=pfa_id,
                                      currency=currency, balance=0, status=AccountStatus.ACTIVE.value)
            .on_conflict_do_nothing()
        )
        return await self.session.scalar(
            select(Account).where(Account.kind == AccountKind.PFA_POOL, Account.pfa_id == pfa_id,
                                  Account.currency == currency)
        )

    async def open_wallet(self, pensioner_id: uuid.UUID) -> Account:
        await self.session.execute(
            pg_insert(Account).values(id=uuid.uuid4(), kind=AccountKind.PENSIONER_WALLET.value,
                                      pensioner_id=pensioner_id, currency=settings.currency, balance=0,
                                      status=AccountStatus.ACTIVE.value)
            .on_conflict_do_nothing(index_elements=["pensioner_id"])
        )
        return await self.wallet_of(pensioner_id)

    async def wallet_of(self, pensioner_id: uuid.UUID) -> Account | None:
        return await self.session.scalar(select(Account).where(Account.pensioner_id == pensioner_id))

    async def wallets_by_pensioner(self, pensioner_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Account]:
        ids = list(pensioner_ids)
        if not ids:
            return {}
        rows = await self.session.scalars(select(Account).where(Account.pensioner_id.in_(ids)))
        return {a.pensioner_id: a for a in rows}

    # ------------------------------------------------------------ locking & posting
    async def lock_accounts(self, account_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Account]:
        ids = sorted(set(account_ids))
        rows = await self.session.scalars(
            select(Account).where(Account.id.in_(ids)).order_by(Account.id).with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        locked = {a.id: a for a in rows}
        if len(locked) != len(ids):
            raise BusinessRuleViolation("Ledger account not found")
        return locked

    def apply_locked(self, tx: LedgerTransaction, legs: Sequence[Leg], locked: dict[uuid.UUID, Account]) -> None:
        """Validate and apply a balanced posting to already-locked accounts.
        Raises before mutating anything if the posting is invalid."""
        if len(legs) < 2 or sum(a for _, a in legs) != 0:
            raise BusinessRuleViolation("Unbalanced ledger posting")
        projected: dict[uuid.UUID, int] = {}
        for account_id, amount in legs:
            acc = locked[account_id]
            if acc.currency != tx.currency:
                raise BusinessRuleViolation("Currency mismatch")
            if amount < 0 and acc.status == AccountStatus.FROZEN:
                raise BusinessRuleViolation("Account is frozen", code="account_frozen")
            new_balance = projected.get(account_id, acc.balance) + amount
            if new_balance < 0 and acc.kind != AccountKind.EXTERNAL_FUNDING:
                raise InsufficientFunds("Insufficient balance")
            projected[account_id] = new_balance
        self.session.add(tx)
        for account_id, amount in legs:
            acc = locked[account_id]
            acc.balance += amount
            self.session.add(LedgerEntry(transaction_id=tx.id, account_id=account_id, amount=amount,
                                         balance_after=acc.balance))

    async def post(self, tx: LedgerTransaction, legs: Sequence[Leg]) -> LedgerTransaction:
        if tx.id is None:
            tx.id = uuid.uuid4()
        locked = await self.lock_accounts(a for a, _ in legs)
        self.apply_locked(tx, legs, locked)
        await self.session.flush()
        return tx

    # ------------------------------------------------------------ factory helpers
    @staticmethod
    def new_tx(*, type: TxType, amount: int, reference: str, status: TxStatus = TxStatus.SUCCESS,
               **fields) -> LedgerTransaction:
        tx = LedgerTransaction(id=uuid.uuid4(), type=type, amount=amount, reference=reference, status=status,
                               currency=settings.currency, **fields)
        if status != TxStatus.PENDING:
            tx.completed_at = utcnow()
        return tx

    # ------------------------------------------------------------ queries
    async def history(self, pensioner_id: uuid.UUID, *, limit: int, cursor: str | None,
                      types: list[TxType] | None = None) -> tuple[list[LedgerTransaction], str | None]:
        q = (select(LedgerTransaction).where(LedgerTransaction.pensioner_id == pensioner_id)
             .order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc()).limit(limit + 1))
        if types:
            q = q.where(LedgerTransaction.type.in_(types))
        if cursor:
            ts, rid = decode_cursor(cursor)
            q = q.where(tuple_(LedgerTransaction.created_at, LedgerTransaction.id) < tuple_(ts, rid))
        rows = list((await self.session.scalars(q)).all())
        next_cursor = encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id) if len(rows) > limit else None
        return rows[:limit], next_cursor

    async def get_for_pensioner(self, tx_id: uuid.UUID, pensioner_id: uuid.UUID) -> LedgerTransaction | None:
        return await self.session.scalar(
            select(LedgerTransaction).where(and_(LedgerTransaction.id == tx_id,
                                                 LedgerTransaction.pensioner_id == pensioner_id))
        )
