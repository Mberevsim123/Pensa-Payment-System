"""Wallet module: external payout destinations (mobile-money / bank-linked
e-wallets) that a pensioner links to their profile."""
from __future__ import annotations

import enum
import uuid

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamped, UUIDPk
from app.db.types import str_enum


class LinkedAccountType(str, enum.Enum):
    MOBILE_MONEY = "MOBILE_MONEY"
    BANK = "BANK"


class LinkedAccountStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    REMOVED = "REMOVED"


class LinkedAccount(UUIDPk, Timestamped, Base):
    __tablename__ = "linked_accounts"
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="CASCADE"))
    type: Mapped[LinkedAccountType] = mapped_column(str_enum(LinkedAccountType, "linked_account_type"))
    provider: Mapped[str] = mapped_column(String(24))
    institution_code: Mapped[str] = mapped_column(String(12))
    institution_name: Mapped[str] = mapped_column(String(80))
    account_number_encrypted: Mapped[str] = mapped_column(Text)
    account_number_hash: Mapped[str] = mapped_column(String(64))
    account_last4: Mapped[str] = mapped_column(String(4))
    account_name: Mapped[str] = mapped_column(String(120))
    recipient_code: Mapped[str] = mapped_column(String(64))  # provider transfer-recipient handle
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    auto_payout: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    status: Mapped[LinkedAccountStatus] = mapped_column(str_enum(LinkedAccountStatus, "linked_account_status"),
                                                        default=LinkedAccountStatus.ACTIVE)

    __table_args__ = (
        Index("uq_linked_accounts_active", "pensioner_id", "institution_code", "account_number_hash", unique=True,
              postgresql_where=text("status = 'ACTIVE'")),
        # At most one default destination per pensioner.
        Index("uq_linked_accounts_default", "pensioner_id", unique=True,
              postgresql_where=text("is_default AND status = 'ACTIVE'")),
    )
