"""Consented provider-independent KYC, provenance and webhook receipt hashes.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_pensioners_kyc_status"), "pensioners", type_="check")
    op.create_check_constraint("kyc_status", "pensioners",
                              "kyc_status IN ('UNREGISTERED','PENDING','REVIEW_REQUIRED','VERIFIED','REJECTED')")
    op.add_column("pensioners", sa.Column("kyc_provider", sa.String(24)))
    op.add_column("pensioners", sa.Column("kyc_environment", sa.String(24)))
    op.create_table(
        "kyc_consents",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("pensioner_id", sa.UUID(), sa.ForeignKey("pensioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("id_type", sa.String(3), nullable=False),
        sa.Column("notice_version", sa.String(40), nullable=False),
        sa.Column("purpose", sa.String(40), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("ip", sa.String(64)),
        sa.Column("request_id", sa.String(64)),
        sa.CheckConstraint("id_type IN ('NIN','BVN')", name="id_type"),
    )
    op.create_index("ix_kyc_consents_pensioner_id", "kyc_consents", ["pensioner_id"])
    op.create_table(
        "kyc_verifications",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("pensioner_id", sa.UUID(), sa.ForeignKey("pensioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("consent_id", sa.UUID(), sa.ForeignKey("kyc_consents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("id_type", sa.String(3), nullable=False),
        sa.Column("identifier_hash", sa.String(64), nullable=False),
        sa.Column("identifier_masked", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(80), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("environment", sa.String(24), nullable=False),
        sa.Column("status", sa.Enum("PENDING", "VERIFIED", "REJECTED", "REVIEW_REQUIRED", "ERROR", "CANCELLED",
                                    name="verification_status", native_enum=False, create_constraint=True, length=24),
                  nullable=False),
        sa.Column("reason_code", sa.String(40)),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("first_name_match", sa.Boolean()),
        sa.Column("last_name_match", sa.Boolean()),
        sa.Column("date_of_birth_match", sa.Boolean()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id_type IN ('NIN','BVN')", name="id_type"),
        sa.UniqueConstraint("pensioner_id", "idempotency_key"),
    )
    op.create_index("ix_kyc_verifications_pensioner_created", "kyc_verifications", ["pensioner_id", "created_at"])
    op.create_table(
        "kyc_webhook_receipts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("reference_hash", sa.String(64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("kyc_webhook_receipts")
    op.drop_table("kyc_verifications")
    op.drop_table("kyc_consents")
    op.drop_column("pensioners", "kyc_environment")
    op.drop_column("pensioners", "kyc_provider")
    op.execute("UPDATE pensioners SET kyc_status = 'UNREGISTERED' WHERE kyc_status IN ('PENDING','REVIEW_REQUIRED')")
    op.drop_constraint(op.f("ck_pensioners_kyc_status"), "pensioners", type_="check")
    op.create_check_constraint("kyc_status", "pensioners", "kyc_status IN ('UNREGISTERED','VERIFIED','REJECTED')")
