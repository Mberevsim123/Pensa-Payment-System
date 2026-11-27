"""Add wallet transfer transaction types."""
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f('ck_transactions_tx_type'), 'transactions', type_='check')
    op.create_check_constraint('tx_type', 'transactions', "type IN ('POOL_FUNDING','DISBURSEMENT','OVERRIDE_DISBURSEMENT','PAYOUT','PAYOUT_REVERSAL','DEPOSIT','TRANSFER_OUT','TRANSFER_IN')")


def downgrade():
    op.drop_constraint(op.f('ck_transactions_tx_type'), 'transactions', type_='check')
    op.create_check_constraint('tx_type', 'transactions', "type IN ('POOL_FUNDING','DISBURSEMENT','OVERRIDE_DISBURSEMENT','PAYOUT','PAYOUT_REVERSAL')")
