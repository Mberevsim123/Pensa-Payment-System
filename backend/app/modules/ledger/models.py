"""Double-entry ledger. Every money movement is a `LedgerTransaction` with >= 2
`LedgerEntry` rows whose signed amounts sum to zero. Balances are cached on
`Account` and updated under row locks in the same DB transaction."""
from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamped, UUIDPk
from app.db.types import str_enum


class AccountKind(str, enum.Enum):
    PENSIONER_WALLET = "PENSIONER_WALLET"  # a pensioner's digital wallet
    PFA_POOL = "PFA_POOL"  # funds a PFA has set aside for disbursement
    PAYOUT_CLEARING = "PAYOUT_CLEARING"  # in-flight withdrawals awaiting provider confirmation
    EXTERNAL_SETTLEMENT = "EXTERNAL_SETTLEMENT"  # money that has left the platform
    EXTERNAL_FUNDING = "EXTERNAL_FUNDING"  # contra account for inflows (may go negative)


SYSTEM_KINDS = (AccountKind.PAYOUT_CLEARING, AccountKind.EXTERNAL_SETTLEMENT, AccountKind.EXTERNAL_FUNDING)


class AccountStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"


class TxType(str, enum.Enum):
    POOL_FUNDING = "POOL_FUNDING"
    DISBURSEMENT = "DISBURSEMENT"
    OVERRIDE_DISBURSEMENT = "OVERRIDE_DISBURSEMENT"
    PAYOUT = "PAYOUT"
    PAYOUT_REVERSAL = "PAYOUT_REVERSAL"
    DEPOSIT = "DEPOSIT"
    TRANSFER_OUT = "TRANSFER_OUT"
    TRANSFER_IN = "TRANSFER_IN"


class TxStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REVERSED = "REVERSED"


class Account(UUIDPk, Timestamped, Base):
    __tablename__ = "accounts"
    kind: Mapped[AccountKind] = mapped_column(str_enum(AccountKind, "account_kind"))
    pensioner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"),
                                                           unique=True)
    pfa_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"))
    currency: Mapped[str] = mapped_column(String(3), default="NGN", server_default="NGN")
    balance: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    status: Mapped[AccountStatus] = mapped_column(str_enum(AccountStatus, "account_status"),
                                                  default=AccountStatus.ACTIVE)

    __table_args__ = (
        # The core money invariant, enforced by the database itself.
        CheckConstraint("balance >= 0 OR kind = 'EXTERNAL_FUNDING'", name="non_negative_balance"),
        CheckConstraint("kind <> 'PENSIONER_WALLET' OR pensioner_id IS NOT NULL", name="wallet_has_owner"),
        CheckConstraint("kind <> 'PFA_POOL' OR pfa_id IS NOT NULL", name="pool_has_pfa"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        Index("uq_accounts_pfa_pool", "pfa_id", "currency", unique=True,
              postgresql_where=text("kind = 'PFA_POOL'")),
        Index("uq_accounts_system_kind", "kind", "currency", unique=True,
              postgresql_where=text("kind IN ('PAYOUT_CLEARING','EXTERNAL_SETTLEMENT','EXTERNAL_FUNDING')")),
    )


class LedgerTransaction(UUIDPk, Timestamped, Base):
    __tablename__ = "transactions"
    reference: Mapped[str] = mapped_column(String(64), unique=True)
    type: Mapped[TxType] = mapped_column(str_enum(TxType, "tx_type"))
    status: Mapped[TxStatus] = mapped_column(str_enum(TxStatus, "tx_status"))
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", server_default="NGN")
    pensioner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"))
    pfa_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"))
    initiated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    linked_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("linked_accounts.id",
                                                                           ondelete="RESTRICT"))
    related_transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id",
                                                                                ondelete="RESTRICT"))
    provider: Mapped[str | None] = mapped_column(String(24))
    provider_reference: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(255))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, server_default=text("'{}'::jsonb"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    entries: Mapped[list[LedgerEntry]] = relationship(back_populates="transaction", lazy="raise")

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("status = 'PENDING' OR completed_at IS NOT NULL", name="terminal_has_completed_at"),
        Index("uq_transactions_idempotency", "initiated_by", "idempotency_key", unique=True,
              postgresql_where=text("idempotency_key IS NOT NULL")),
        Index("uq_transactions_provider_ref", "provider", "provider_reference", unique=True,
              postgresql_where=text("provider_reference IS NOT NULL")),
        # Keyset pagination of a pensioner's history.
        Index("ix_transactions_pensioner_history", "pensioner_id", text("created_at DESC"), text("id DESC")),
        Index("ix_transactions_pending", "type", "created_at", postgresql_where=text("status = 'PENDING'")),
        Index("ix_transactions_pfa_type_created", "pfa_id", "type", "created_at"),
    )


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transaction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"),
                                                      index=True)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    amount: Mapped[int] = mapped_column(BigInteger)  # signed: + credit, - debit
    balance_after: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    transaction: Mapped[LedgerTransaction] = relationship(back_populates="entries", lazy="raise")

    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_non_zero"),
        Index("ix_ledger_entries_account_id_id", "account_id", "id"),
    )
