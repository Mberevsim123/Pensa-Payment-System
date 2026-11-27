from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPk
from app.db.types import str_enum


class VerificationStatus(str, enum.Enum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    ERROR = "ERROR"
    CANCELLED = "CANCELLED"


class KycConsent(UUIDPk, Base):
    __tablename__ = "kyc_consents"
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"), index=True)
    id_type: Mapped[str] = mapped_column(String(3))
    notice_version: Mapped[str] = mapped_column(String(40))
    purpose: Mapped[str] = mapped_column(String(40), default="pension_identity_verification")
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (CheckConstraint("id_type IN ('NIN','BVN')", name="id_type"),)


class KycVerification(UUIDPk, Base):
    __tablename__ = "kyc_verifications"
    pensioner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pensioners.id", ondelete="RESTRICT"))
    consent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("kyc_consents.id", ondelete="RESTRICT"))
    id_type: Mapped[str] = mapped_column(String(3))
    identifier_hash: Mapped[str] = mapped_column(String(64))
    identifier_masked: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    fingerprint: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(24))
    environment: Mapped[str] = mapped_column(String(24))
    status: Mapped[VerificationStatus] = mapped_column(str_enum(VerificationStatus, "verification_status"))
    reason_code: Mapped[str | None] = mapped_column(String(40))
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    first_name_match: Mapped[bool | None] = mapped_column(Boolean)
    last_name_match: Mapped[bool | None] = mapped_column(Boolean)
    date_of_birth_match: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("pensioner_id", "idempotency_key"),
        CheckConstraint("id_type IN ('NIN','BVN')", name="id_type"),
        Index("ix_kyc_verifications_pensioner_created", "pensioner_id", "created_at"),
    )


class KycWebhookReceipt(UUIDPk, Base):
    __tablename__ = "kyc_webhook_receipts"
    payload_hash: Mapped[str] = mapped_column(String(64), unique=True)
    reference_hash: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
