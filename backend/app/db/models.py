"""Import every model so metadata is complete (Alembic, tests)."""
from app.db.base import Base  # noqa: F401
from app.modules.audit.models import AuditLog  # noqa: F401
from app.modules.disbursement.models import DisbursementItem, DisbursementRun, OverrideRequest  # noqa: F401
from app.modules.identity.models import AuthSession, LivenessCheck, Pensioner, Pfa, User  # noqa: F401
from app.modules.kyc.models import KycConsent, KycVerification, KycWebhookReceipt  # noqa: F401
from app.modules.ledger.models import Account, LedgerEntry, LedgerTransaction  # noqa: F401
from app.modules.notifications.models import Notification, PushToken  # noqa: F401
from app.modules.wallet.models import LinkedAccount  # noqa: F401
