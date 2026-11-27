"""Identity module services: authentication & sessions, pensioner onboarding
(NIN/BVN verification against the PFA enrolment record), liveness, and
back-office pensioner management."""
from __future__ import annotations

import base64
import binascii
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import func, or_, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.config import settings
from app.core.deps import RequestCtx
from app.core.errors import BusinessRuleViolation, Conflict, DomainError, Forbidden, NotFound, Unauthorized
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rbac import ROLE_PERMISSIONS, Principal
from app.core.security import (
    blind_index, create_access_token, decrypt_field, encrypt_field, hash_secret, mask, new_refresh_token,
    sha256_hex, utcnow, verify_secret,
)
from app.modules.audit.service import AuditService
from app.modules.identity import schemas as s
from app.modules.identity.models import (
    AuthSession, KycStatus, LivenessCheck, LivenessStatus, Pensioner, PensionerStatus, Pfa, Role, User,
)
from app.modules.ledger.models import Account, AccountStatus
from app.modules.ledger.service import LedgerService
from app.providers.identity import liveness_provider

LIVENESS_ACTIONS = ["BLINK", "TURN_LEFT", "TURN_RIGHT", "SMILE", "NOD"]
LIVENESS_MAX_ATTEMPTS = 3
LIVENESS_PASS_SCORE = 0.8
MAX_FRAME_BYTES = 800_000
NO_MATCH = "We couldn't match these details to an enrolled pension record. Please contact your PFA."


def _id_hash(id_type: str, number: str) -> str:
    return blind_index(number, namespace=id_type.lower())


class AuthService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.audit = AuditService(session)

    # ------------------------------------------------------------ registration (FR1, FR2)
    async def register_pensioner(self, data: s.RegisterIn, ctx: RequestCtx) -> s.TokenPair:
        if not any((data.id_type, data.id_number, data.date_of_birth)):
            user = User(id=uuid.uuid4(), email=data.email, phone=data.phone, full_name="Pensa user",
                        password_hash=hash_secret(data.password), role=Role.PENSIONER, pfa_id=None)
            self.session.add(user)
            try:
                await self.session.flush()
            except IntegrityError:
                await self.session.rollback()
                raise Conflict("Phone number or email is already in use", code="contact_in_use")
            principal = Principal(user.id, user.role, None, uuid.uuid4())
            await self.audit.record("user.registered", "user", user.id, actor=principal,
                                    ip=ctx.ip, request_id=ctx.request_id)
            tokens = await self._open_session(user, ctx)
            await self.session.commit()
            return tokens
        if not all((data.id_type, data.id_number, data.date_of_birth)):
            raise BusinessRuleViolation("Identity details must be supplied together", code="identity_not_matched")
        col = Pensioner.nin_hash if data.id_type == "NIN" else Pensioner.bvn_hash
        pensioner = await self.session.scalar(
            select(Pensioner).where(col == _id_hash(data.id_type, data.id_number)).with_for_update(key_share=True)
        )
        # Same message for "not enrolled" and "DOB mismatch" to prevent identity probing.
        if pensioner is None or pensioner.date_of_birth != data.date_of_birth:
            raise BusinessRuleViolation(NO_MATCH, code="identity_not_matched")
        if pensioner.user_id is not None:
            raise Conflict("This pension record is already registered. Please sign in.", code="already_registered")
        if pensioner.status != PensionerStatus.ACTIVE:
            raise Forbidden("This pension record is not active. Please contact your PFA.")

        user = User(id=uuid.uuid4(), email=data.email, phone=data.phone, full_name=pensioner.full_name,
                    password_hash=hash_secret(data.password), role=Role.PENSIONER, pfa_id=pensioner.pfa_id)
        self.session.add(user)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("Phone number or email is already in use", code="contact_in_use")
        pensioner.user_id = user.id
        # This legacy NIN/DOB input links a PFA enrolment. Government KYC is a
        # separate, consented operation; credentials never imply verified identity.
        pensioner.kyc_status = KycStatus.PENDING
        pensioner.kyc_verified_at = None
        await LedgerService(self.session).open_wallet(pensioner.id)
        principal = Principal(user.id, user.role, user.pfa_id, uuid.uuid4())
        await self.audit.record("pensioner.registered", "pensioner", pensioner.id, actor=principal,
                                new={"user_id": str(user.id), "id_type": data.id_type, "kyc": "PENDING"},
                                ip=ctx.ip, request_id=ctx.request_id)
        tokens = await self._open_session(user, ctx)
        await self.session.commit()
        return tokens

    # ------------------------------------------------------------ login / sessions
    async def login(self, data: s.LoginIn, ctx: RequestCtx) -> s.TokenPair:
        ident = data.identifier.strip().lower()
        try:
            phone = s.normalize_phone(ident)
        except ValueError:
            phone = None
        user = await self.session.scalar(
            select(User).where(or_(User.email == ident, User.phone == (phone or ident))).with_for_update(key_share=True)
        )
        now = utcnow()
        if user and user.locked_until and user.locked_until > now:
            raise Unauthorized("Account temporarily locked after failed attempts. Try again later.",
                               code="account_locked")
        if not verify_secret(data.password, user.password_hash if user else None) or not user:
            if user:
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= settings.max_failed_logins:
                    user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
                    user.failed_login_attempts = 0
                    await self.audit.record("auth.locked", "user", user.id, ip=ctx.ip, request_id=ctx.request_id)
                await self.session.commit()
            raise Unauthorized("Invalid credentials", code="invalid_credentials")
        if not user.is_active:
            raise Forbidden("This account has been deactivated")
        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        tokens = await self._open_session(user, ctx)
        await self.session.commit()
        return tokens

    async def _open_session(self, user: User, ctx: RequestCtx, family_id: uuid.UUID | None = None) -> s.TokenPair:
        raw = new_refresh_token()
        sess = AuthSession(id=uuid.uuid4(), user_id=user.id, family_id=family_id or uuid.uuid4(),
                           refresh_token_hash=sha256_hex(raw),
                           expires_at=utcnow() + timedelta(days=settings.refresh_token_days),
                           user_agent=(ctx.user_agent or "")[:255], ip=ctx.ip)
        self.session.add(sess)
        access = create_access_token(user_id=user.id, role=user.role.value, pfa_id=user.pfa_id, session_id=sess.id)
        return s.TokenPair(access_token=access, refresh_token=raw, expires_in=settings.access_token_minutes * 60)

    async def refresh(self, raw_token: str, ctx: RequestCtx) -> s.TokenPair:
        sess = await self.session.scalar(
            select(AuthSession).where(AuthSession.refresh_token_hash == sha256_hex(raw_token)).with_for_update(key_share=True)
        )
        now = utcnow()
        if sess is None:
            raise Unauthorized("Invalid refresh token")
        if sess.rotated_at is not None:
            # A rotated token was replayed: assume theft and kill the whole family.
            await self.session.execute(update(AuthSession).where(
                AuthSession.family_id == sess.family_id, AuthSession.revoked_at.is_(None)).values(revoked_at=now))
            await self.audit.record("auth.refresh_reuse_detected", "user", sess.user_id, ip=ctx.ip,
                                    request_id=ctx.request_id)
            await self.session.commit()
            raise Unauthorized("Session invalidated. Please sign in again.", code="session_revoked")
        if sess.revoked_at is not None or sess.expires_at <= now:
            raise Unauthorized("Session expired. Please sign in again.", code="session_expired")
        user = await self.session.get(User, sess.user_id)
        if not user or not user.is_active:
            raise Unauthorized("Account unavailable")
        sess.rotated_at = now
        sess.revoked_at = now
        tokens = await self._open_session(user, ctx, family_id=sess.family_id)
        await self.session.commit()
        return tokens

    async def logout(self, principal: Principal) -> None:
        await self.session.execute(update(AuthSession).where(
            AuthSession.id == principal.session_id, AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
        await self.session.commit()

    async def list_sessions(self, principal: Principal) -> list[s.SessionOut]:
        rows = (await self.session.scalars(
            select(AuthSession).where(AuthSession.user_id == principal.user_id, AuthSession.revoked_at.is_(None),
                                      AuthSession.expires_at > utcnow()).order_by(AuthSession.created_at.desc())
        )).all()
        return [s.SessionOut.model_validate(r).model_copy(update={"current": r.id == principal.session_id})
                for r in rows]

    async def revoke_session(self, principal: Principal, session_id: uuid.UUID) -> None:
        res = await self.session.execute(update(AuthSession).where(
            AuthSession.id == session_id, AuthSession.user_id == principal.user_id,
            AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
        if not res.rowcount:
            raise NotFound("Session not found")
        await self.session.commit()

    # ------------------------------------------------------------ profile / credentials
    async def me(self, principal: Principal) -> s.MeOut:
        row = (await self.session.execute(
            select(User, Pfa.name, Pensioner).outerjoin(Pfa, Pfa.id == User.pfa_id)
            .outerjoin(Pensioner, Pensioner.user_id == User.id).where(User.id == principal.user_id)
        )).first()
        if row is None:
            raise NotFound("User not found")
        user, pfa_name, pensioner = row
        return s.MeOut(
            id=user.id, full_name=user.full_name, email=user.email, phone=user.phone, role=user.role,
            pfa_id=user.pfa_id, pfa_name=pfa_name, has_pin=user.pin_hash is not None,
            permissions=sorted(p.value for p in ROLE_PERMISSIONS[user.role]),
            pensioner=s.PensionerBrief.model_validate(pensioner) if pensioner else None,
        )

    async def set_pin(self, principal: Principal, data: s.SetPinIn, ctx: RequestCtx) -> None:
        user = await self.session.get(User, principal.user_id, with_for_update={"key_share": True})
        if not verify_secret(data.password, user.password_hash):
            raise Unauthorized("Password is incorrect", code="invalid_credentials")
        had_pin = user.pin_hash is not None
        user.pin_hash = hash_secret(data.pin)
        user.failed_pin_attempts, user.pin_locked_until = 0, None
        await self.audit.record("auth.pin_changed" if had_pin else "auth.pin_set", "user", user.id,
                                actor=principal, ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()

    async def change_password(self, principal: Principal, data: s.ChangePasswordIn, ctx: RequestCtx) -> None:
        user = await self.session.get(User, principal.user_id, with_for_update={"key_share": True})
        if not verify_secret(data.current_password, user.password_hash):
            raise Unauthorized("Current password is incorrect", code="invalid_credentials")
        user.password_hash = hash_secret(data.new_password)
        # Sign out every other device.
        await self.session.execute(update(AuthSession).where(
            AuthSession.user_id == user.id, AuthSession.id != principal.session_id,
            AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
        await self.audit.record("auth.password_changed", "user", user.id, actor=principal, ip=ctx.ip,
                                request_id=ctx.request_id)
        await self.session.commit()


async def verify_transaction_pin(session: AsyncSession, user_id: uuid.UUID, pin: str) -> None:
    """Checks a 4-digit transaction PIN with lockout. Failure counters are
    committed immediately (they must survive the caller's rollback)."""
    user = await session.get(User, user_id, with_for_update={"key_share": True})
    now = utcnow()
    if user.pin_hash is None:
        raise BusinessRuleViolation("Set a transaction PIN first", code="pin_not_set")
    if user.pin_locked_until and user.pin_locked_until > now:
        raise Forbidden("PIN locked after too many attempts. Try again later.", code="pin_locked")
    if not verify_secret(pin, user.pin_hash):
        user.failed_pin_attempts += 1
        left = settings.max_pin_attempts - user.failed_pin_attempts
        if left <= 0:
            user.pin_locked_until = now + timedelta(minutes=settings.lockout_minutes)
            user.failed_pin_attempts = 0
        await session.commit()
        raise Unauthorized("Incorrect PIN", code="invalid_pin", details={"attempts_left": max(left, 0)})
    if user.failed_pin_attempts:
        user.failed_pin_attempts = 0


# ====================================================================== liveness (FR3)
class LivenessService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _own_pensioner(self, principal: Principal, lock: bool = False) -> Pensioner:
        q = select(Pensioner).where(Pensioner.user_id == principal.user_id)
        p = await self.session.scalar(q.with_for_update(key_share=True) if lock else q)
        if p is None:
            raise NotFound("Pensioner profile not found")
        return p

    async def issue(self, principal: Principal) -> s.LivenessChallengeOut:
        p = await self._own_pensioner(principal)
        rng = secrets.SystemRandom()
        check = LivenessCheck(id=uuid.uuid4(), pensioner_id=p.id, actions=rng.sample(LIVENESS_ACTIONS, 3),
                              nonce=secrets.token_hex(16),
                              expires_at=utcnow() + timedelta(seconds=settings.liveness_challenge_ttl_seconds))
        self.session.add(check)
        await self.session.commit()
        return s.LivenessChallengeOut(challenge_id=check.id, actions=check.actions, expires_at=check.expires_at)

    async def submit(self, principal: Principal, data: s.LivenessSubmitIn, ctx: RequestCtx) -> s.LivenessResultOut:
        p = await self._own_pensioner(principal, lock=True)
        check = await self.session.scalar(select(LivenessCheck).where(
            LivenessCheck.id == data.challenge_id, LivenessCheck.pensioner_id == p.id).with_for_update(key_share=True))
        if check is None:
            raise NotFound("Challenge not found")
        if check.status != LivenessStatus.ISSUED or check.expires_at <= utcnow():
            raise BusinessRuleViolation("Challenge expired. Start a new verification.", code="challenge_expired")
        try:
            frames = [base64.b64decode(f, validate=True) for f in data.frames]
        except (binascii.Error, ValueError):
            raise DomainError("Frames must be base64-encoded images", code="invalid_frames")
        if any(len(f) > MAX_FRAME_BYTES for f in frames):
            raise DomainError("Each frame must be under 800 KB", code="frame_too_large")

        score = await liveness_provider.score(check.actions, frames)  # frames are never persisted (NDPR)
        check.attempts += 1
        check.score = score
        passed = score >= LIVENESS_PASS_SCORE
        audit = AuditService(self.session)
        if passed:
            check.status, check.completed_at = LivenessStatus.PASSED, utcnow()
            old = p.liveness_valid_until
            p.liveness_valid_until = utcnow() + timedelta(days=settings.liveness_validity_days)
            await audit.record("liveness.passed", "pensioner", p.id, actor=principal,
                               old={"valid_until": old}, new={"valid_until": p.liveness_valid_until,
                                                              "score": score}, ip=ctx.ip, request_id=ctx.request_id)
            await events.publish(self.session, [events.LivenessVerified(
                principal.user_id, p.liveness_valid_until.strftime("%d %b %Y"))])
        elif check.attempts >= LIVENESS_MAX_ATTEMPTS:
            check.status, check.completed_at = LivenessStatus.FAILED, utcnow()
            await audit.record("liveness.failed", "pensioner", p.id, actor=principal, new={"score": score},
                               ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        return s.LivenessResultOut(passed=passed, score=score,
                                   valid_until=p.liveness_valid_until if passed else None,
                                   attempts_left=0 if passed else max(LIVENESS_MAX_ATTEMPTS - check.attempts, 0))


# ====================================================================== back-office
def pensioner_out(p: Pensioner, balance: int | None = None) -> s.PensionerOut:
    return s.PensionerOut(
        id=p.id, pfa_id=p.pfa_id, rsa_pin=p.rsa_pin, first_name=p.first_name, last_name=p.last_name,
        date_of_birth=p.date_of_birth, contact_phone=p.contact_phone, address=p.address,
        nin_masked=mask(decrypt_field(p.nin_encrypted)),
        bvn_masked=mask(decrypt_field(p.bvn_encrypted)) if p.bvn_encrypted else None,
        monthly_pension_kobo=p.monthly_pension_kobo, status=p.status, kyc_status=p.kyc_status,
        liveness_valid_until=p.liveness_valid_until, registered=p.user_id is not None,
        wallet_balance=balance, created_at=p.created_at,
    )


class PensionerAdminService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.audit = AuditService(session)

    async def enroll(self, principal: Principal, data: s.PensionerEnrollIn, ctx: RequestCtx) -> s.PensionerOut:
        pfa_id = principal.pfa_scope or data.pfa_id
        if pfa_id is None:
            raise DomainError("pfa_id is required", code="pfa_required")
        if not await self.session.scalar(select(Pfa.id).where(Pfa.id == pfa_id, Pfa.is_active)):
            raise NotFound("PFA not found")
        p = Pensioner(
            id=uuid.uuid4(), pfa_id=pfa_id, rsa_pin=data.rsa_pin, first_name=data.first_name.strip().title(),
            last_name=data.last_name.strip().title(), date_of_birth=data.date_of_birth,
            contact_phone=data.contact_phone, address=data.address,
            nin_encrypted=encrypt_field(data.nin), nin_hash=_id_hash("NIN", data.nin),
            bvn_encrypted=encrypt_field(data.bvn) if data.bvn else None,
            bvn_hash=_id_hash("BVN", data.bvn) if data.bvn else None,
            monthly_pension_kobo=data.monthly_pension_kobo,
        )
        self.session.add(p)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("A pensioner with this RSA PIN, NIN or BVN already exists", code="duplicate_pensioner")
        await self.audit.record("pensioner.enrolled", "pensioner", p.id, actor=principal, new={
            "rsa_pin": p.rsa_pin, "name": p.full_name, "nin": mask(data.nin),
            "monthly_pension_kobo": p.monthly_pension_kobo, "pfa_id": pfa_id,
        }, ip=ctx.ip, request_id=ctx.request_id)
        await self.session.commit()
        await self.session.refresh(p)
        return pensioner_out(p)

    async def list(self, principal: Principal, *, q: str | None, status: PensionerStatus | None,
                   kyc: KycStatus | None, liveness_expired: bool | None, limit: int, cursor: str | None):
        stmt = (select(Pensioner, Account.balance).outerjoin(Account, Account.pensioner_id == Pensioner.id)
                .order_by(Pensioner.created_at.desc(), Pensioner.id.desc()).limit(limit + 1))
        if principal.pfa_scope:
            stmt = stmt.where(Pensioner.pfa_id == principal.pfa_scope)
        if status:
            stmt = stmt.where(Pensioner.status == status)
        if kyc:
            stmt = stmt.where(Pensioner.kyc_status == kyc)
        if liveness_expired is True:
            stmt = stmt.where(or_(Pensioner.liveness_valid_until.is_(None),
                                  Pensioner.liveness_valid_until < utcnow()))
        if q:
            term = q.strip()
            if term.upper().startswith("PEN"):
                stmt = stmt.where(Pensioner.rsa_pin == term.upper())
            else:
                like = f"{term.lower()}%"
                stmt = stmt.where(or_(func.lower(Pensioner.last_name).like(like),
                                      func.lower(Pensioner.first_name).like(like)))
        if cursor:
            ts, rid = decode_cursor(cursor)
            stmt = stmt.where(tuple_(Pensioner.created_at, Pensioner.id) < tuple_(ts, rid))
        rows = (await self.session.execute(stmt)).all()
        nxt = encode_cursor(rows[limit - 1][0].created_at, rows[limit - 1][0].id) if len(rows) > limit else None
        return [pensioner_out(p, bal) for p, bal in rows[:limit]], nxt

    async def get(self, principal: Principal, pensioner_id: uuid.UUID) -> s.PensionerOut:
        row = (await self.session.execute(
            select(Pensioner, Account.balance).outerjoin(Account, Account.pensioner_id == Pensioner.id)
            .where(Pensioner.id == pensioner_id))).first()
        if row is None:
            raise NotFound("Pensioner not found")
        principal.ensure_pfa_access(row[0].pfa_id)
        return pensioner_out(*row)

    async def update_status(self, principal: Principal, pensioner_id: uuid.UUID, data: s.PensionerStatusIn,
                            ctx: RequestCtx) -> s.PensionerOut:
        p = await self.session.scalar(select(Pensioner).where(Pensioner.id == pensioner_id).with_for_update(key_share=True))
        if p is None:
            raise NotFound("Pensioner not found")
        principal.ensure_pfa_access(p.pfa_id)
        if p.status == PensionerStatus.DECEASED:
            raise BusinessRuleViolation("Deceased records cannot be changed", code="record_closed")
        old = p.status
        p.status = data.status
        # Suspended / deceased pensioners' wallets are frozen: no withdrawals, no new pay.
        frozen = AccountStatus.ACTIVE if data.status == PensionerStatus.ACTIVE else AccountStatus.FROZEN
        await self.session.execute(update(Account).where(Account.pensioner_id == p.id).values(status=frozen))
        await self.audit.record("pensioner.status_changed", "pensioner", p.id, actor=principal,
                                old={"status": old}, new={"status": data.status, "reason": data.reason},
                                ip=ctx.ip, request_id=ctx.request_id)
        if p.user_id and old != data.status:
            await events.publish(self.session, [events.AccountStatusChanged(p.user_id, data.status.value)])
        await self.session.commit()
        return await self.get(principal, p.id)
