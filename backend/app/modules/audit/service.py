"""Audit service: append to the hash chain, query, and verify integrity."""
from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import Principal
from app.core.security import utcnow
from app.modules.audit.models import AuditLog

GENESIS_HASH = "0" * 64
_CHAIN_LOCK_KEY = 0x50454E5341  # serialises appends so the chain never forks


def _jsonable(value):
    return json.loads(json.dumps(value, default=str)) if value is not None else None


def _digest(prev_hash: str, row: dict) -> str:
    canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


def _row_material(log: AuditLog) -> dict:
    return {
        "actor_id": str(log.actor_id) if log.actor_id else None,
        "actor_role": log.actor_role,
        "action": log.action,
        "entity_type": log.entity_type,
        "entity_id": log.entity_id,
        "old_value": log.old_value,
        "new_value": log.new_value,
        "ip": log.ip,
        "created_at": log.created_at.isoformat(),
    }


class AuditService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def record(
        self,
        action: str,
        entity_type: str,
        entity_id: str | uuid.UUID | None,
        *,
        actor: Principal | None = None,
        old: dict | None = None,
        new: dict | None = None,
        ip: str | None = None,
        request_id: str | None = None,
    ) -> AuditLog:
        """Must be called inside the business transaction it describes, so the
        audit row commits (or rolls back) atomically with the change."""
        await self.session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_KEY})
        prev = await self.session.scalar(select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1))
        log = AuditLog(
            actor_id=actor.user_id if actor else None,
            actor_role=actor.role.value if actor else "SYSTEM",
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id else None,
            old_value=_jsonable(old),
            new_value=_jsonable(new),
            ip=ip,
            request_id=request_id,
            created_at=utcnow(),
            prev_hash=prev or GENESIS_HASH,
        )
        log.hash = _digest(log.prev_hash, _row_material(log))
        self.session.add(log)
        return log

    async def list(
        self, *, entity_type: str | None, entity_id: str | None, action: str | None,
        actor_id: uuid.UUID | None, before_id: int | None, limit: int,
    ) -> list[AuditLog]:
        q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
        if entity_type:
            q = q.where(AuditLog.entity_type == entity_type)
        if entity_id:
            q = q.where(AuditLog.entity_id == entity_id)
        if action:
            q = q.where(AuditLog.action == action)
        if actor_id:
            q = q.where(AuditLog.actor_id == actor_id)
        if before_id:
            q = q.where(AuditLog.id < before_id)
        return list((await self.session.scalars(q)).all())

    async def verify_chain(self, batch: int = 5000) -> dict:
        """Streams the whole log in id order and recomputes every hash."""
        prev, checked, last_id = GENESIS_HASH, 0, 0
        while True:
            rows = (await self.session.scalars(
                select(AuditLog).where(AuditLog.id > last_id).order_by(AuditLog.id).limit(batch)
            )).all()
            if not rows:
                break
            for log in rows:
                if log.prev_hash != prev or _digest(prev, _row_material(log)) != log.hash:
                    return {"valid": False, "checked": checked, "broken_at_id": log.id}
                prev, last_id, checked = log.hash, log.id, checked + 1
        return {"valid": True, "checked": checked, "head_hash": prev, "verified_at": utcnow().isoformat()}

