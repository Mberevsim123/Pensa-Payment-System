"""Disbursement module: monthly runs, per-pensioner items, and the two-level
maker-checker workflow for manual overrides."""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamped, UUIDPk
from app.db.types import str_enum
from app.modules.ledger.models import LedgerTransaction  # noqa: F401

PERIOD_CHECK = "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'"


class RunStatus(str, enum.Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    CANCELLED = "CANCELLED"


class RunTrigger(str, enum.Enum):
    MANUAL = "MANUAL"
    SCHEDULED = "SCHEDULED"


class ItemStatus(str, enum.Enum):
    PENDING = "PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class SkipReason(str, enum.Enum):
    NOT_REGISTERED = "NOT_REGISTERED"
    KYC_NOT_VERIFIED = "KYC_NOT_VERIFIED"
    LIVENESS_EXPIRED = "LIVENESS_EXPIRED"
    PENSIONER_INACTIVE = "PENSIONER_INACTIVE"
    WALLET_UNAVAILABLE = "WALLET_UNAVAILABLE"
    INSUFFICIENT_POOL_FUNDS = "INSUFFICIENT_POOL_FUNDS"


class OverrideStatus(str, enum.Enum):
    PENDING_L1 = "PENDING_L1"  # awaiting PFA checker
    PENDING_L2 = "PENDING_L2"  # awaiting PenCom official
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"


class DisbursementRun(UUIDPk, Timestamped, Base):
    __tablename__ = "disbursement_runs"
    pfa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"))
    period: Mapped[str] = mapped_column(String(7))
    scheduled_date: Mapped[date] = mapped_column(Date)
    trigger: Mapped[RunTrigger] = mapped_column(str_enum(RunTrigger, "run_trigger"))
    status: Mapped[RunStatus] = mapped_column(str_enum(RunStatus, "run_status"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eligible_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    paid_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    paid_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # One run per PFA per month: the first line of defence against double payment.
        Index("uq_disbursement_runs_pfa_period", "pfa_id", "period", unique=True,
              postgresql_where=text("status <> 'CANCELLED'")),
        CheckConstraint(PERIOD_CHECK, name="period_format"),
        # Maker-checker enforced by the database: approver can never be the creator.
        CheckConstraint("approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by",
                        name="maker_checker"),
        CheckConstraint("paid_amount <= total_amount", name="paid_le_total"),
        Index("ix_disbursement_runs_status", "status"),
    )


class DisbursementItem(UUIDPk, Timestamped, Base):
    __tablename__ = "disbursement_items"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("disbursement_runs.id", ondelete="RESTRICT"))
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"))
    period: Mapped[str] = mapped_column(String(7))
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[ItemStatus] = mapped_column(str_enum(ItemStatus, "item_status"))
    reason: Mapped[SkipReason | None] = mapped_column(str_enum(SkipReason, "skip_reason"))
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"),
                                                             unique=True)
    # Declared so the unit-of-work inserts the ledger transaction before updating the item.
    transaction: Mapped["LedgerTransaction | None"] = relationship(lazy="raise")

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(PERIOD_CHECK, name="period_format"),
        CheckConstraint("status <> 'PAID' OR transaction_id IS NOT NULL", name="paid_has_transaction"),
        Index("ix_disbursement_items_run_status", "run_id", "status"),
        # A pensioner can be paid at most once per period, across all runs.
        Index("uq_disbursement_items_pensioner_period", "pensioner_id", "period", unique=True),
    )


class OverrideRequest(UUIDPk, Timestamped, Base):
    __tablename__ = "override_requests"
    pfa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"))
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"))
    amount: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[OverrideStatus] = mapped_column(str_enum(OverrideStatus, "override_status"),
                                                   default=OverrideStatus.PENDING_L1)
    maker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    l1_checker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    l1_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    l2_checker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    l2_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"),
                                                             unique=True)
    transaction: Mapped["LedgerTransaction | None"] = relationship(lazy="raise")

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("length(reason) >= 10", name="reason_min_length"),
        CheckConstraint("l1_checker_id IS NULL OR l1_checker_id <> maker_id", name="l1_not_maker"),
        CheckConstraint("l2_checker_id IS NULL OR (l2_checker_id <> maker_id AND l2_checker_id <> l1_checker_id)",
                        name="l2_distinct"),
        CheckConstraint("status <> 'EXECUTED' OR transaction_id IS NOT NULL", name="executed_has_transaction"),
        Index("ix_override_requests_pfa_status", "pfa_id", "status"),
    )
