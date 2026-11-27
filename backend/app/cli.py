"""Operational commands.

    python -m app.cli seed            # demo PFAs, staff, pensioners, funded pool, one paid month
    python -m app.cli run-scheduled   # FR5 scheduled disbursement for today
    python -m app.cli worker          # notification dispatcher + scheduler loop
    python -m app.cli verify-audit    # recompute the audit hash chain
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import date, timedelta

from sqlalchemy import select

import app.bootstrap  # noqa: F401
from app.core.deps import RequestCtx
from app.core.rbac import Principal
from app.core.security import blind_index, encrypt_field, hash_secret, utcnow
from app.db.session import SessionFactory
from app.modules.admin.service import AdminService, FundPoolIn
from app.modules.audit.service import AuditService
from app.modules.disbursement.service import DisbursementService
from app.modules.identity.models import KycStatus, Pensioner, Pfa, Role, User
from app.modules.ledger.service import LedgerService
from app.modules.wallet.models import LinkedAccount, LinkedAccountType

CTX = RequestCtx(ip="127.0.0.1", user_agent="seed", request_id="seed")
DEMO_PASSWORD = "Pensa@2026"
FIRST = ["Adaeze", "Ibrahim", "Oluwaseun", "Chinedu", "Fatima", "Emeka", "Ngozi", "Musa", "Yetunde", "Bello",
         "Funmilayo", "Aliyu", "Ifeoma", "Tunde", "Hadiza", "Uche", "Kemi", "Garba", "Amaka", "Sani"]
LAST = ["Okafor", "Musa", "Adeyemi", "Eze", "Bello", "Nwosu", "Okeke", "Danjuma", "Balogun", "Abubakar",
        "Ogunleye", "Yusuf", "Obi", "Bakare", "Lawal", "Nnamdi", "Afolabi", "Ibrahim", "Chukwu", "Mohammed"]


async def seed() -> None:
    async with SessionFactory() as s:
        if await s.scalar(select(User.id).where(User.email == "admin@pensa.ng")):
            print("Already seeded.")
            return
        await LedgerService(s).ensure_system_accounts()
        pfa1 = Pfa(id=uuid.uuid4(), code="STANBIC", name="Stanbic IBTC Pension Managers", pay_day=25)
        pfa2 = Pfa(id=uuid.uuid4(), code="ARM", name="ARM Pension Managers", pay_day=27)
        s.add_all([pfa1, pfa2])
        await s.flush()

        def staff(name, email, phone, role, pfa=None):
            u = User(id=uuid.uuid4(), full_name=name, email=email, phone=phone, role=role, pfa_id=pfa,
                     password_hash=hash_secret(DEMO_PASSWORD))
            s.add(u)
            return u

        sysadmin = staff("System Administrator", "admin@pensa.ng", "+2348000000001", Role.SYSTEM_ADMIN)
        maker = staff("Aisha Bello (Maker)", "maker@stanbic.ng", "+2348000000002", Role.PFA_ADMIN, pfa1.id)
        checker = staff("Tunde Bakare (Checker)", "checker@stanbic.ng", "+2348000000003", Role.PFA_ADMIN, pfa1.id)
        staff("Ifeoma Obi", "ops@arm.ng", "+2348000000004", Role.PFA_ADMIN, pfa2.id)
        staff("Garba Lawal (PenCom)", "officer@pencom.gov.ng", "+2348000000005", Role.PENCOM_OFFICIAL)

        # Pensioners: index 0 is the fully-onboarded demo user; others await self-registration.
        pensioners: list[Pensioner] = []
        for i in range(40):
            nin = f"{12345678900 + i}"
            dob = date(1950 + i % 12, 1 + i % 12, 1 + i % 27)
            p = Pensioner(id=uuid.uuid4(), pfa_id=pfa1.id if i < 30 else pfa2.id, rsa_pin=f"PEN{100200300400 + i}",
                          first_name=FIRST[i % 20], last_name=LAST[(i * 7) % 20], date_of_birth=dob,
                          contact_phone=f"+234803{1000000 + i:07d}", address="Abuja, FCT",
                          nin_encrypted=encrypt_field(nin), nin_hash=blind_index(nin, namespace="nin"),
                          monthly_pension_kobo=(85_000 + (i % 8) * 15_000) * 100)
            pensioners.append(p)
        s.add_all(pensioners)
        await s.flush()

        # Demo pensioner 0 (and a few others) are registered + live-verified so runs pay them.
        ledger = LedgerService(s)
        for i, p in enumerate(pensioners[:12]):
            u = User(id=uuid.uuid4(), full_name=p.full_name, phone=p.contact_phone,
                     email="pensioner@pensa.ng" if i == 0 else None, role=Role.PENSIONER, pfa_id=p.pfa_id,
                     password_hash=hash_secret(DEMO_PASSWORD), pin_hash=hash_secret("2468") if i == 0 else None)
            s.add(u)
            await s.flush()
            p.user_id, p.kyc_status, p.kyc_verified_at = u.id, KycStatus.VERIFIED, utcnow()
            p.liveness_valid_until = utcnow() + timedelta(days=200 if i != 3 else -5)  # #3 has lapsed
            await ledger.open_wallet(p.id)
            if i == 0:
                s.add(LinkedAccount(
                    id=uuid.uuid4(), pensioner_id=p.id, type=LinkedAccountType.MOBILE_MONEY, provider="sandbox",
                    institution_code="999992", institution_name="OPay",
                    account_number_encrypted=encrypt_field("8031234567"),
                    account_number_hash=blind_index("8031234567", namespace="acct"), account_last4="4567",
                    account_name=p.full_name.upper(), recipient_code="RCP_sbxdemo00000001", is_default=True))
        await s.commit()

        sys_p = Principal(sysadmin.id, Role.SYSTEM_ADMIN, None, uuid.uuid4())
        await AdminService(s).fund_pool(sys_p, pfa1.id, FundPoolIn(amount_kobo=250_000_000_00,
                                                                   external_reference="SEED-STANBIC-0001"), CTX)
        await AdminService(s).fund_pool(sys_p, pfa2.id, FundPoolIn(amount_kobo=50_000_000_00,
                                                                   external_reference="SEED-ARM-0001"), CTX)

        # Pay last month through the real maker-checker flow so the demo has history.
        last = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        mk = Principal(maker.id, Role.PFA_ADMIN, pfa1.id, uuid.uuid4())
        ck = Principal(checker.id, Role.PFA_ADMIN, pfa1.id, uuid.uuid4())
        svc = DisbursementService(s)
        run = await svc.create_run(mk, pfa1.id, last, ctx=CTX)
        await svc.approve_run(ck, run.id, CTX)
        await svc.execute_run(ck, run.id, CTX)

        demo = pensioners[0]
        print("Seed complete.\n")
        print(f"  Password for every demo account: {DEMO_PASSWORD}")
        print("  System admin ........ admin@pensa.ng")
        print("  PFA maker / checker . maker@stanbic.ng / checker@stanbic.ng")
        print("  PenCom official ..... officer@pencom.gov.ng")
        print(f"  Pensioner ........... pensioner@pensa.ng  (PIN 2468, {demo.full_name})")
        p = pensioners[15]
        print(f"\n  Try self-registration with NIN {12345678900 + 15} and DOB {p.date_of_birth.isoformat()}"
              f" ({p.full_name})")


async def verify_audit() -> None:
    async with SessionFactory() as s:
        print(await AuditService(s).verify_chain())


async def run_scheduled() -> None:
    async with SessionFactory() as s:
        print(await DisbursementService(s).run_scheduled())


async def worker() -> None:
    from app.jobs import start_background_jobs

    await asyncio.gather(*start_background_jobs())


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    fn = {"seed": seed, "verify-audit": verify_audit, "run-scheduled": run_scheduled, "worker": worker}.get(cmd)
    if fn is None:
        print(__doc__)
        sys.exit(1)
    asyncio.run(fn())
