"""Bind trusted payments to a merchant recipient.

Revision ID: b128aef23190
Revises: ce8a8aa6c3b2
"""
from alembic import op
import sqlalchemy as sa

revision = "b128aef23190"
down_revision = "ce8a8aa6c3b2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("trusted_transaction") as batch_op:
        batch_op.add_column(sa.Column("recipient_user_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_trusted_transaction_recipient", "user", ["recipient_user_id"], ["id"])
        batch_op.create_index("ix_trusted_transaction_recipient_user_id", ["recipient_user_id"])


def downgrade():
    with op.batch_alter_table("trusted_transaction") as batch_op:
        batch_op.drop_index("ix_trusted_transaction_recipient_user_id")
        batch_op.drop_constraint("fk_trusted_transaction_recipient", type_="foreignkey")
        batch_op.drop_column("recipient_user_id")
