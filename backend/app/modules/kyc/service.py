"""KYC orchestration: ownership, consent, idempotency, matching and audit.

Provider I/O runs after committing the pending attempt, without a DB row lock or
the global audit-chain lock. Completion rechecks consent and claims under lock.
"""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import RequestCtx
from app.core.errors import BusinessRuleViolation, Conflict, Forbidden, NotFound, Unauthorized
from app.core.rbac import Principal
from app.core.security import blind_index, mask, utcnow
from app.modules.audit.service import AuditService
from app.modules.identity.models import AuthSession, KycStatus, Pensioner, PensionerStatus, Role, User
from app.modules.kyc import schemas as s
from app.modules.kyc.models import KycConsent, KycVerification, VerificationStatus as Status
from app.modules.kyc.policy import match_identity
from app.providers.kyc import IdType, IdentityClaims, KycProvider, KycProviderFailure


class KycService:
    def __init__(self, session: AsyncSession):
        self.session, self.audit = session, AuditService(session)

    async def own_pensioner(self, principal: Principal, *, lock: bool = True) -> Pensioner:
        user = await self.session.get(User, principal.user_id)
        auth = await self.session.get(AuthSession, principal.session_id)
        if not user or not user.is_active or not auth or auth.user_id != user.id or auth.revoked_at or auth.expires_at <= utcnow():
            raise Unauthorized("Session unavailable. Please sign in again.")
        if user.role != Role.PENSIONER:
            raise Forbidden("KYC is available only for your own pensioner profile")
        query = select(Pensioner).where(Pensioner.user_id == user.id)
        p = await self.session.scalar(query.with_for_update(key_share=True) if lock else query)
        if p is None:
            raise NotFound("Pensioner profile not found")
        return p

    async def _audit(self, action: str, entity, principal: Principal, ctx: RequestCtx, **details):
        await self.audit.record(action, "kyc", entity.id, actor=principal, new=details,
                                ip=ctx.ip[:64], request_id=(ctx.request_id or "")[:64])

    async def grant_consent(self, principal: Principal, data: s.ConsentIn, ctx: RequestCtx) -> s.ConsentOut:
        p = await self.own_pensioner(principal)
        if data.notice_version != settings.kyc_consent_version:
            raise BusinessRuleViolation("Read and accept the current KYC notice", code="consent_version")
        consent = KycConsent(id=uuid.uuid4(), pensioner_id=p.id, id_type=data.id_type,
                             notice_version=data.notice_version, granted_at=utcnow(),
                             expires_at=utcnow() + timedelta(days=settings.kyc_consent_days),
                             ip=ctx.ip[:64], request_id=(ctx.request_id or "")[:64])
        self.session.add(consent)
        await self.session.flush()
        await self._audit("kyc.consent_granted", consent, principal, ctx,
                          id_type=data.id_type, notice_version=data.notice_version)
        await self.session.commit()
        return s.ConsentOut.model_validate(consent)

    async def list_consents(self, principal: Principal) -> list[s.ConsentOut]:
        p = await self.own_pensioner(principal, lock=False)
        rows = (await self.session.scalars(select(KycConsent).where(KycConsent.pensioner_id == p.id)
                                           .order_by(KycConsent.granted_at.desc()).limit(100))).all()
        return [s.ConsentOut.model_validate(r) for r in rows]

    async def revoke_consent(self, principal: Principal, consent_id: uuid.UUID, ctx: RequestCtx) -> s.ConsentOut:
        p = await self.own_pensioner(principal)
        consent = await self.session.scalar(select(KycConsent).where(
            KycConsent.id == consent_id, KycConsent.pensioner_id == p.id).with_for_update(key_share=True))
        if consent is None:
            raise NotFound("Consent not found")
        if consent.revoked_at is None:
            consent.revoked_at = utcnow()
            pending = (await self.session.scalars(select(KycVerification).where(
                KycVerification.consent_id == consent.id, KycVerification.status == Status.PENDING))).all()
            for row in pending:
                row.status, row.reason_code, row.completed_at = Status.CANCELLED, "consent_revoked", utcnow()
            await self._audit("kyc.consent_revoked", consent, principal, ctx)
            await self.session.flush()
            await self._summary(p)
            await self.session.commit()
        return s.ConsentOut.model_validate(consent)

    async def _summary(self, p: Pensioner):
        # Consent expiry limits new processing. Revocation also removes that
        # consent's verification from current financial eligibility, retaining history.
        query = select(KycVerification).join(KycConsent).where(
            KycVerification.pensioner_id == p.id, KycConsent.revoked_at.is_(None),
            KycVerification.status == Status.VERIFIED)
        if settings.is_production:
            query = query.where(KycVerification.provider == "dojah", KycVerification.environment == "production")
        verified = await self.session.scalar(query.order_by(KycVerification.completed_at.desc()).limit(1))
        if verified:
            p.kyc_status, p.kyc_verified_at = KycStatus.VERIFIED, verified.completed_at
            p.kyc_provider, p.kyc_environment = verified.provider, verified.environment
        else:
            last = await self.session.scalar(select(KycVerification).where(
                KycVerification.pensioner_id == p.id).order_by(KycVerification.created_at.desc()).limit(1))
            p.kyc_status = {Status.REJECTED: KycStatus.REJECTED, Status.REVIEW_REQUIRED: KycStatus.REVIEW_REQUIRED}.get(
                last.status if last else None, KycStatus.PENDING)
            p.kyc_verified_at, p.kyc_provider, p.kyc_environment = None, None, None

    @staticmethod
    def _claims(p: Pensioner) -> IdentityClaims:
        return IdentityClaims(p.first_name, p.last_name, p.date_of_birth)

    @staticmethod
    def _fingerprint(p: Pensioner, kind: IdType, identifier_hash: str, consent_id: uuid.UUID) -> str:
        return blind_index(json.dumps([kind, identifier_hash, str(consent_id), p.first_name, p.last_name,
                                       p.date_of_birth.isoformat()]), namespace="kyc-request")

    async def _expire_pending(self, p: Pensioner, principal: Principal, ctx: RequestCtx):
        rows = (await self.session.scalars(select(KycVerification).where(
            KycVerification.pensioner_id == p.id, KycVerification.status == Status.PENDING,
            KycVerification.expires_at <= utcnow()))).all()
        for row in rows:
            row.status, row.reason_code, row.retryable, row.completed_at = Status.ERROR, "verification_interrupted", True, utcnow()
            await self._audit("kyc.verification_interrupted", row, principal, ctx)
        if rows:
            await self.session.flush()
            await self._summary(p)

    async def verify(self, principal: Principal, kind: IdType, data: s.VerifyIn, key: str,
                     provider: KycProvider, ctx: RequestCtx) -> s.VerificationOut:
        p = await self.own_pensioner(principal)
        await self._expire_pending(p, principal, ctx)
        identifier_hash = blind_index(data.id_number, namespace=kind.lower())
        fingerprint = self._fingerprint(p, kind, identifier_hash, data.consent_id)
        existing = await self.session.scalar(select(KycVerification).where(
            KycVerification.pensioner_id == p.id, KycVerification.idempotency_key == key))
        if existing:
            if existing.fingerprint != fingerprint:
                raise Conflict("Idempotency key was used for a different request", code="idempotency_conflict")
            await self.session.commit()
            return s.VerificationOut.model_validate(existing)
        consent = await self.session.scalar(select(KycConsent).where(
            KycConsent.id == data.consent_id, KycConsent.pensioner_id == p.id))
        if (consent is None or consent.id_type != kind or consent.revoked_at or consent.expires_at <= utcnow()
                or consent.notice_version != settings.kyc_consent_version):
            raise Forbidden("Valid consent for this identifier type is required", code="consent_required")
        if p.status != PensionerStatus.ACTIVE:
            raise Forbidden("This pension record is not active")
        if await self.session.scalar(select(KycVerification.id).where(
            KycVerification.pensioner_id == p.id, KycVerification.status == Status.PENDING)):
            raise Conflict("Identity verification is already in progress", code="verification_in_progress")
        if settings.is_production and (provider.name != "dojah" or provider.environment != "production"):
            raise Forbidden("Production identity verification is unavailable")
        row = KycVerification(id=uuid.uuid4(), pensioner_id=p.id, consent_id=consent.id, id_type=kind,
                              identifier_hash=identifier_hash, identifier_masked=mask(data.id_number),
                              idempotency_key=key, fingerprint=fingerprint, provider=provider.name,
                              environment=provider.environment, status=Status.PENDING, retryable=False,
                              created_at=utcnow(), expires_at=utcnow() + timedelta(seconds=settings.kyc_attempt_ttl_seconds))
        claims = self._claims(p)
        enrolled_hash = p.nin_hash if kind == "NIN" else p.bvn_hash
        self.session.add(row)
        await self.session.flush()
        await self._audit("kyc.verification_requested", row, principal, ctx,
                          id_type=kind, provider=row.provider, environment=row.environment,
                          consent_id=str(consent.id), identifier_masked=row.identifier_masked)
        await self.session.commit()

        evidence, failure = None, None
        if enrolled_hash == identifier_hash:
            try:
                evidence = await provider.verify(kind, data.id_number, claims)
            except KycProviderFailure as exc:
                failure = exc

        # Refresh objects because consent may have been revoked by another session
        # during the provider call. A terminal/expired attempt never gets revived.
        verification_id = row.id
        self.session.expire_all()
        p = await self.own_pensioner(principal)
        row = await self.session.get(KycVerification, verification_id)
        consent = await self.session.get(KycConsent, data.consent_id)
        if row.status != Status.PENDING:
            await self.session.commit()
            return s.VerificationOut.model_validate(row)
        current_hash = p.nin_hash if kind == "NIN" else p.bvn_hash
        if (consent.revoked_at or consent.expires_at <= utcnow()
                or consent.notice_version != settings.kyc_consent_version or p.status != PensionerStatus.ACTIVE
                or current_hash != enrolled_hash or fingerprint != self._fingerprint(p, kind, identifier_hash, consent.id)):
            row.status, row.reason_code = Status.CANCELLED, "verification_context_changed"
        elif row.expires_at <= utcnow():
            row.status, row.reason_code, row.retryable = Status.ERROR, "verification_interrupted", True
        elif failure:
            row.status, row.reason_code, row.retryable = Status.ERROR, failure.code, failure.retryable
        elif evidence is None:
            row.status, row.reason_code = Status.REJECTED, "identity_not_matched"
        else:
            row.status, matches = match_identity(evidence, claims)
            row.first_name_match, row.last_name_match, row.date_of_birth_match = matches
            row.reason_code = {Status.REJECTED: "identity_not_matched",
                               Status.REVIEW_REQUIRED: "insufficient_match_evidence"}.get(row.status)
        row.completed_at = utcnow()
        await self.session.flush()
        await self._summary(p)
        await self._audit("kyc.verification_completed", row, principal, ctx,
                          status=row.status.value, reason_code=row.reason_code, provider=row.provider,
                          environment=row.environment)
        await self.session.commit()
        return s.VerificationOut.model_validate(row)

    async def get_verification(self, principal: Principal, verification_id: uuid.UUID, ctx: RequestCtx) -> s.VerificationOut:
        p = await self.own_pensioner(principal)
        await self._expire_pending(p, principal, ctx)
        row = await self.session.scalar(select(KycVerification).where(
            KycVerification.id == verification_id, KycVerification.pensioner_id == p.id))
        if row is None:
            raise NotFound("Verification not found")
        await self.session.commit()
        return s.VerificationOut.model_validate(row)

    async def list_verifications(self, principal: Principal, ctx: RequestCtx) -> list[s.VerificationOut]:
        p = await self.own_pensioner(principal)
        await self._expire_pending(p, principal, ctx)
        rows = (await self.session.scalars(select(KycVerification).where(KycVerification.pensioner_id == p.id)
                                           .order_by(KycVerification.created_at.desc()).limit(100))).all()
        await self.session.commit()
        return [s.VerificationOut.model_validate(row) for row in rows]
