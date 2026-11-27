from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/pensionpay_test")
os.environ["ENVIRONMENT"] = "test"
os.environ["DEBUG"] = "false"
os.environ["BCRYPT_ROUNDS"] = "4"  # fast tests; production uses 12
os.environ["USSD_API_KEY"] = "test-ussd-key"
os.environ["REDIS_URL"] = ""
os.environ["IDENTITY_PROVIDER"] = "mock"
os.environ["PAYMENT_PROVIDER"] = "sandbox"
os.environ["SMS_PROVIDER"] = "console"

import base64  # noqa: E402
import uuid  # noqa: E402
from datetime import date, timedelta  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import event, select, text, update  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import utcnow  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.db.session import SessionFactory, engine  # noqa: E402
from app.db.sql_objects import all_statements  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.identity.models import Pensioner  # noqa: E402
from app.providers.kyc import IdentityClaims, MockKycProvider, get_kyc_provider  # noqa: E402

settings.redis_url = None
PASSWORD = "Secret123"
PIN = "4826"
FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2048


@pytest.fixture(autouse=True)
def mock_kyc():
    provider = MockKycProvider()
    app.dependency_overrides[get_kyc_provider] = lambda: provider
    yield provider
    app.dependency_overrides.pop(get_kyc_provider, None)


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
        for stmt in all_statements():
            await c.execute(text(stmt))
    yield
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean():
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as c:
        await c.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    async with app.router.lifespan_context(app):
        yield


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1") as c:
        yield c


@pytest.fixture
def query_counter():
    """Counts SQL statements, to prove endpoints don't do N+1 queries."""
    counter = {"n": 0}

    def _cb(*_a, **_k):
        counter["n"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", _cb)
    yield counter
    event.remove(engine.sync_engine, "before_cursor_execute", _cb)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class World:
    """Test data builder that goes through the public API wherever possible."""

    def __init__(self, client: httpx.AsyncClient):
        self.c = client
        self._n = 0

    async def sysadmin(self) -> str:
        from app.core.security import hash_secret
        from app.modules.identity.models import Role, User

        async with SessionFactory() as s:
            if not await s.scalar(select(User).where(User.email == "root@test.ng")):
                s.add(User(id=uuid.uuid4(), email="root@test.ng", phone="+2348099999999", full_name="Root",
                           password_hash=hash_secret(PASSWORD), role=Role.SYSTEM_ADMIN))
                await s.commit()
        return await self.login("root@test.ng")

    async def login(self, ident: str, password: str = PASSWORD) -> str:
        r = await self.c.post("/auth/login", json={"identifier": ident, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    async def pfa(self, code: str = "PFA1", fund_kobo: int = 0) -> str:
        root = await self.sysadmin()
        r = await self.c.post("/admin/pfas", json={"code": code, "name": f"{code} Pensions"}, headers=auth(root))
        assert r.status_code == 201, r.text
        pfa_id = r.json()["id"]
        if fund_kobo:
            await self.fund(pfa_id, fund_kobo)
        return pfa_id

    async def fund(self, pfa_id: str, amount: int) -> None:
        root = await self.sysadmin()
        r = await self.c.post(f"/admin/pfas/{pfa_id}/pool/fund", headers=auth(root),
                              json={"amount_kobo": amount, "external_reference": f"REF-{uuid.uuid4().hex[:10]}"})
        assert r.status_code == 201, r.text

    async def staff(self, role: str, pfa_id: str | None = None) -> tuple[str, str]:
        root = await self.sysadmin()
        self._n += 1
        email = f"{role.lower()}{self._n}@test.ng"
        r = await self.c.post("/admin/staff", headers=auth(root), json={
            "full_name": f"{role} {self._n}", "email": email, "phone": f"+23480100{self._n:05d}",
            "password": PASSWORD, "role": role, "pfa_id": pfa_id})
        assert r.status_code == 201, r.text
        return r.json()["id"], await self.login(email)

    async def enroll(self, admin_token: str, *, monthly: int = 100_000_00, first="Ada", last="Obi",
                     dob=date(1955, 5, 5)) -> dict:
        self._n += 1
        nin = f"{70000000000 + self._n}"
        r = await self.c.post("/admin/pensioners", headers=auth(admin_token), json={
            "rsa_pin": f"PEN{500000000000 + self._n}", "first_name": first, "last_name": last,
            "date_of_birth": dob.isoformat(), "contact_phone": f"+23481200{self._n:05d}", "nin": nin,
            "monthly_pension_kobo": monthly})
        assert r.status_code == 201, r.text
        return {**r.json(), "nin": nin, "dob": dob.isoformat()}

    async def register(self, enrolled: dict, *, phone: str | None = None, live: bool = True,
                       with_pin: bool = True, verified: bool = True) -> str:
        self._n += 1
        r = await self.c.post("/auth/register", json={
            "id_type": "NIN", "id_number": enrolled["nin"], "date_of_birth": enrolled["dob"],
            "phone": phone or f"+23490300{self._n:05d}", "password": PASSWORD})
        assert r.status_code == 201, r.text
        token = r.json()["access_token"]
        if verified:
            # Explicit synthetic registry evidence; never echo claims in the provider.
            provider = app.dependency_overrides[get_kyc_provider]()
            provider.registry["NIN", enrolled["nin"]] = IdentityClaims(
                enrolled["first_name"], enrolled["last_name"], date.fromisoformat(enrolled["dob"]))
            consent = await self.c.post("/identity/kyc/consents", headers=auth(token), json={
                "id_type": "NIN", "notice_version": settings.kyc_consent_version, "accepted": True})
            assert consent.status_code == 201, consent.text
            result = await self.c.post("/identity/kyc/verifications/nin", headers={
                **auth(token), "Idempotency-Key": uuid.uuid4().hex}, json={
                "consent_id": consent.json()["id"], "id_number": enrolled["nin"]})
            assert result.status_code == 201 and result.json()["status"] == "VERIFIED", result.text
        if live:
            await self.pass_liveness(token)
        if with_pin:
            r = await self.c.put("/auth/pin", headers=auth(token), json={"password": PASSWORD, "pin": PIN})
            assert r.status_code == 204, r.text
        return token

    async def pass_liveness(self, token: str) -> None:
        ch = (await self.c.post("/identity/liveness/challenge", headers=auth(token))).json()
        frames = [base64.b64encode(FAKE_JPEG).decode()] * len(ch["actions"])
        r = await self.c.post("/identity/liveness/verify", headers=auth(token),
                              json={"challenge_id": ch["challenge_id"], "frames": frames})
        assert r.json()["passed"], r.text

    async def expire_liveness(self, pensioner_id: str) -> None:
        async with SessionFactory() as s:
            await s.execute(update(Pensioner).where(Pensioner.id == uuid.UUID(pensioner_id))
                            .values(liveness_valid_until=utcnow() - timedelta(days=1)))
            await s.commit()

    async def paid_pensioner(self, monthly: int = 100_000_00, **kw) -> tuple[str, str, str]:
        """PFA + maker/checker + one registered pensioner paid for one month.
        Returns (pensioner_token, pensioner_id, pfa_id)."""
        pfa_id = await self.pfa(fund_kobo=monthly * 10)
        _, maker = await self.staff("PFA_ADMIN", pfa_id)
        _, checker = await self.staff("PFA_ADMIN", pfa_id)
        p = await self.enroll(maker, monthly=monthly, **kw)
        token = await self.register(p)
        run = (await self.c.post("/admin/disbursements/runs", headers=auth(maker), json={"period": "2026-10"})).json()
        await self.c.post(f"/admin/disbursements/runs/{run['id']}/approve", headers=auth(checker))
        r = await self.c.post(f"/admin/disbursements/runs/{run['id']}/execute", headers=auth(checker))
        assert r.json()["paid_count"] == 1, r.text
        return token, p["id"], pfa_id


@pytest.fixture
def world(client) -> World:
    return World(client)
