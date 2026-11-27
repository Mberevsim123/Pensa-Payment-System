"""Identity module: PFAs, users (all roles), pensioners, sessions, liveness."""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, SmallInteger,
    String, Text, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamped, UUIDPk
from app.db.types import str_enum


class Role(str, enum.Enum):
    PENSIONER = "PENSIONER"
    PFA_ADMIN = "PFA_ADMIN"
    PENCOM_OFFICIAL = "PENCOM_OFFICIAL"
    SYSTEM_ADMIN = "SYSTEM_ADMIN"


class PensionerStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DECEASED = "DECEASED"


class KycStatus(str, enum.Enum):
    UNREGISTERED = "UNREGISTERED"  # enrolled by PFA, pensioner hasn't onboarded
    PENDING = "PENDING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    VERIFIED = "VERIFIED"  # NIN/BVN matched against NIMC/NIBSS
    REJECTED = "REJECTED"


class LivenessStatus(str, enum.Enum):
    ISSUED = "ISSUED"
    PASSED = "PASSED"
    FAILED = "FAILED"


class Pfa(UUIDPk, Timestamped, Base):
    __tablename__ = "pfas"
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    pay_day: Mapped[int] = mapped_column(SmallInteger, default=25)  # day-of-month for scheduled disbursement
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))

    __table_args__ = (CheckConstraint("pay_day BETWEEN 1 AND 28", name="pay_day_range"),)


class User(UUIDPk, Timestamped, Base):
    __tablename__ = "users"
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    full_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(100))
    pin_hash: Mapped[str | None] = mapped_column(String(100))
    role: Mapped[Role] = mapped_column(str_enum(Role, "role"), index=True)
    pfa_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    failed_login_attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_pin_attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    pin_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pfa: Mapped[Pfa | None] = relationship(lazy="raise")

    __table_args__ = (
        # A PFA administrator must always be scoped to exactly one PFA.
        CheckConstraint("role <> 'PFA_ADMIN' OR pfa_id IS NOT NULL", name="pfa_admin_has_pfa"),
        CheckConstraint("email IS NULL OR email = lower(email)", name="email_lowercase"),
    )


class Pensioner(UUIDPk, Timestamped, Base):
    """A pension beneficiary enrolled by a PFA. `user_id` is set once the pensioner
    self-registers on the app and their NIN/BVN is verified."""

    __tablename__ = "pensioners"
    pfa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pfas.id", ondelete="RESTRICT"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), unique=True)
    rsa_pin: Mapped[str] = mapped_column(String(15), unique=True)  # PenCom Retirement Savings Account PIN
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    date_of_birth: Mapped[date] = mapped_column(Date)
    contact_phone: Mapped[str] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(Text)
    # Sensitive identifiers: AES-256-GCM ciphertext + HMAC blind index for lookup/uniqueness.
    nin_encrypted: Mapped[str] = mapped_column(Text)
    nin_hash: Mapped[str] = mapped_column(String(64), unique=True)
    bvn_encrypted: Mapped[str | None] = mapped_column(Text)
    bvn_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    monthly_pension_kobo: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[PensionerStatus] = mapped_column(str_enum(PensionerStatus, "pensioner_status"),
                                                    default=PensionerStatus.ACTIVE)
    kyc_status: Mapped[KycStatus] = mapped_column(str_enum(KycStatus, "kyc_status"), default=KycStatus.UNREGISTERED)
    kyc_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kyc_provider: Mapped[str | None] = mapped_column(String(24))
    kyc_environment: Mapped[str | None] = mapped_column(String(24))
    liveness_valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pfa: Mapped[Pfa] = relationship(lazy="raise")
    user: Mapped[User | None] = relationship(lazy="raise")

    __table_args__ = (
        CheckConstraint("monthly_pension_kobo > 0", name="monthly_pension_positive"),
        CheckConstraint("rsa_pin ~ '^PEN[0-9]{12}$'", name="rsa_pin_format"),
        CheckConstraint("kyc_status <> 'VERIFIED' OR user_id IS NOT NULL", name="verified_has_user"),
        Index("ix_pensioners_pfa_status", "pfa_id", "status"),
        Index("ix_pensioners_liveness_valid_until", "liveness_valid_until"),
        Index("ix_pensioners_name", func.lower(text("last_name")), func.lower(text("first_name"))),
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class AuthSession(UUIDPk, Base):
    """Refresh-token session. Tokens rotate on every refresh; reuse of a rotated
    token revokes the whole family (stolen-token detection)."""

    __tablename__ = "auth_sessions"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_auth_sessions_user_active", "user_id", postgresql_where=text("revoked_at IS NULL")),
    )


class LivenessCheck(UUIDPk, Base):
    __tablename__ = "liveness_checks"
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="CASCADE"))
    actions: Mapped[list] = mapped_column(JSONB)
    nonce: Mapped[str] = mapped_column(String(64))
    status: Mapped[LivenessStatus] = mapped_column(str_enum(LivenessStatus, "liveness_status"),
                                                   default=LivenessStatus.ISSUED)
    score: Mapped[float | None] = mapped_column(Numeric(4, 3))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_liveness_checks_pensioner_created", "pensioner_id", "created_at"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 1)", name="score_range"),
    )
