"""Role-based access control: roles map to permissions; routes declare the
permission they need. PFA admins are additionally scoped to their own PFA."""
from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass

from app.core.errors import Forbidden
from app.modules.identity.models import Role


class Perm(str, enum.Enum):
    # Pensioner self-service
    WALLET_READ_OWN = "wallet:read_own"
    PAYOUT_CREATE_OWN = "payout:create_own"
    LINKED_ACCOUNT_MANAGE_OWN = "linked_account:manage_own"
    LIVENESS_SUBMIT_OWN = "liveness:submit_own"
    # Back-office
    PENSIONER_READ = "pensioner:read"
    PENSIONER_ENROLL = "pensioner:enroll"
    PENSIONER_UPDATE_STATUS = "pensioner:update_status"
    RUN_READ = "run:read"
    RUN_CREATE = "run:create"
    RUN_APPROVE = "run:approve"
    RUN_EXECUTE = "run:execute"
    OVERRIDE_CREATE = "override:create"
    OVERRIDE_APPROVE_L1 = "override:approve_l1"
    OVERRIDE_APPROVE_L2 = "override:approve_l2"
    DASHBOARD_READ = "dashboard:read"
    AUDIT_READ = "audit:read"
    POOL_FUND = "pool:fund"
    USER_MANAGE = "user:manage"
    PFA_MANAGE = "pfa:manage"


ROLE_PERMISSIONS: dict[Role, frozenset[Perm]] = {
    Role.PENSIONER: frozenset({
        Perm.WALLET_READ_OWN, Perm.PAYOUT_CREATE_OWN, Perm.LINKED_ACCOUNT_MANAGE_OWN, Perm.LIVENESS_SUBMIT_OWN,
    }),
    Role.PFA_ADMIN: frozenset({
        Perm.PENSIONER_READ, Perm.PENSIONER_ENROLL, Perm.PENSIONER_UPDATE_STATUS, Perm.RUN_READ, Perm.RUN_CREATE,
        Perm.RUN_APPROVE, Perm.RUN_EXECUTE, Perm.OVERRIDE_CREATE, Perm.OVERRIDE_APPROVE_L1, Perm.DASHBOARD_READ,
    }),
    Role.PENCOM_OFFICIAL: frozenset({
        Perm.PENSIONER_READ, Perm.RUN_READ, Perm.OVERRIDE_APPROVE_L2, Perm.DASHBOARD_READ, Perm.AUDIT_READ,
    }),
    Role.SYSTEM_ADMIN: frozenset(set(Perm) - {
        # Separation of duties: sysadmins operate the platform, they don't move pension money.
        Perm.WALLET_READ_OWN, Perm.PAYOUT_CREATE_OWN, Perm.LINKED_ACCOUNT_MANAGE_OWN, Perm.LIVENESS_SUBMIT_OWN,
        Perm.OVERRIDE_CREATE, Perm.OVERRIDE_APPROVE_L1, Perm.OVERRIDE_APPROVE_L2, Perm.RUN_APPROVE,
    }),
}


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    role: Role
    pfa_id: uuid.UUID | None
    session_id: uuid.UUID

    def has(self, perm: Perm) -> bool:
        return perm in ROLE_PERMISSIONS[self.role]

    def require(self, perm: Perm) -> None:
        if not self.has(perm):
            raise Forbidden("You do not have permission to perform this action", details={"required": perm.value})

    @property
    def pfa_scope(self) -> uuid.UUID | None:
        """None means 'all PFAs' (PenCom / sysadmin); otherwise restrict to this PFA."""
        return self.pfa_id if self.role == Role.PFA_ADMIN else None

    def ensure_pfa_access(self, pfa_id: uuid.UUID) -> None:
        scope = self.pfa_scope
        if scope is not None and scope != pfa_id:
            raise Forbidden("Resource belongs to another PFA")
