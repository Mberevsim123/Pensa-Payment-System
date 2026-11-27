import time

from sqlalchemy import func, select, text

from app.db.session import SessionFactory
from app.modules.ledger.models import Account, LedgerEntry
from tests.conftest import auth


async def ledger_is_balanced() -> bool:
    async with SessionFactory() as s:
        total = await s.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)))
        drift = await s.scalar(text(
            "SELECT count(*) FROM accounts a WHERE a.balance <> "
            "(SELECT coalesce(sum(e.amount),0) FROM ledger_entries e WHERE e.account_id = a.id)"))
    return total == 0 and drift == 0


async def test_maker_checker_run_lifecycle_and_eligibility(world, client):
    pfa = await world.pfa(fund_kobo=10_000_000_00)
    _, maker = await world.staff("PFA_ADMIN", pfa)
    _, checker = await world.staff("PFA_ADMIN", pfa)
    paid = await world.enroll(maker, monthly=150_000_00)
    unregistered = await world.enroll(maker)
    lapsed = await world.enroll(maker)
    tok = await world.register(paid)
    await world.register(lapsed)
    await world.expire_liveness(lapsed["id"])

    run = (await client.post("/admin/disbursements/runs", headers=auth(maker), json={"period": "2026-11"})).json()
    assert run["status"] == "PENDING_APPROVAL" and run["eligible_count"] == 1 and run["skipped_count"] == 2

    # Maker cannot approve or skip approval.
    r = await client.post(f"/admin/disbursements/runs/{run['id']}/approve", headers=auth(maker))
    assert r.status_code == 403 and r.json()["error"]["code"] == "maker_checker"
    r = await client.post(f"/admin/disbursements/runs/{run['id']}/execute", headers=auth(checker))
    assert r.status_code == 422

    await client.post(f"/admin/disbursements/runs/{run['id']}/approve", headers=auth(checker))
    done = (await client.post(f"/admin/disbursements/runs/{run['id']}/execute", headers=auth(checker))).json()
    assert done["status"] == "COMPLETED" and done["paid_count"] == 1 and done["paid_amount"] == 150_000_00

    items = (await client.get(f"/admin/disbursements/runs/{run['id']}/items?status=SKIPPED",
                              headers=auth(maker))).json()["items"]
    assert {i["reason"] for i in items} == {"NOT_REGISTERED", "LIVENESS_EXPIRED"}
    assert {i["pensioner_id"] for i in items} == {unregistered["id"], lapsed["id"]}

    w = (await client.get("/wallet", headers=auth(tok))).json()
    assert w["balance"] == 150_000_00 and w["recent"][0]["direction"] == "CREDIT"
    inbox = (await client.get("/notifications", headers=auth(tok))).json()
    assert inbox["unread"] == 2 and [i["event"] for i in inbox["items"]] == ["pension.credited", "liveness.verified"]
    assert await ledger_is_balanced()


async def test_no_double_payment(world, client):
    tok, _, pfa = await world.paid_pensioner()
    _, maker = await world.staff("PFA_ADMIN", pfa)
    # Same period again -> rejected; executing a completed run again -> rejected.
    r = await client.post("/admin/disbursements/runs", headers=auth(maker), json={"period": "2026-10"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "run_exists"
    runs = (await client.get("/admin/disbursements/runs", headers=auth(maker))).json()
    r = await client.post(f"/admin/disbursements/runs/{runs[0]['id']}/execute", headers=auth(maker))
    assert r.status_code == 422
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 100_000_00


async def test_insufficient_pool_marks_items_failed_and_never_overdraws(world, client):
    pfa = await world.pfa(fund_kobo=150_000_00)
    _, maker = await world.staff("PFA_ADMIN", pfa)
    _, checker = await world.staff("PFA_ADMIN", pfa)
    for _ in range(3):
        await world.register(await world.enroll(maker, monthly=100_000_00))
    run = (await client.post("/admin/disbursements/runs", headers=auth(maker), json={"period": "2026-11"})).json()
    await client.post(f"/admin/disbursements/runs/{run['id']}/approve", headers=auth(checker))
    done = (await client.post(f"/admin/disbursements/runs/{run['id']}/execute", headers=auth(checker))).json()
    assert done["status"] == "COMPLETED_WITH_ERRORS" and done["paid_count"] == 1 and done["failed_count"] == 2
    pool = (await client.get(f"/admin/pfas/{pfa}/pool", headers=auth(maker))).json()
    assert pool["balance_kobo"] == 50_000_00
    assert await ledger_is_balanced()


async def test_two_level_override_maker_checker(world, client):
    tok, pid, pfa = await world.paid_pensioner()
    _, maker = await world.staff("PFA_ADMIN", pfa)
    _, checker = await world.staff("PFA_ADMIN", pfa)
    _, pencom = await world.staff("PENCOM_OFFICIAL")
    root = await world.sysadmin()

    o = (await client.post("/admin/disbursements/overrides", headers=auth(maker), json={
        "pensioner_id": pid, "amount_kobo": 40_000_00, "reason": "Arrears for March 2026 underpayment"})).json()
    assert o["status"] == "PENDING_L1"
    path = f"/admin/disbursements/overrides/{o['id']}/decision"
    assert (await client.post(path, headers=auth(maker), json={"approve": True})).status_code == 403
    assert (await client.post(path, headers=auth(pencom), json={"approve": True})).status_code == 403  # wrong level
    assert (await client.post(path, headers=auth(root), json={"approve": True})).status_code == 403
    r = await client.post(path, headers=auth(checker), json={"approve": True})
    assert r.json()["status"] == "PENDING_L2"
    assert (await client.post(path, headers=auth(checker), json={"approve": True})).status_code == 403
    r = await client.post(path, headers=auth(pencom), json={"approve": True})
    assert r.json()["status"] == "EXECUTED" and r.json()["transaction_id"]
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 140_000_00
    assert await ledger_is_balanced()


async def test_scheduled_disbursement_runs_once(world, client):
    from datetime import date

    from app.modules.disbursement.service import DisbursementService

    pfa = await world.pfa(fund_kobo=10_000_000_00)
    _, maker = await world.staff("PFA_ADMIN", pfa)
    tok = await world.register(await world.enroll(maker))
    async with SessionFactory() as s:
        first = await DisbursementService(s).run_scheduled(date(2026, 12, 26))
    async with SessionFactory() as s:
        second = await DisbursementService(s).run_scheduled(date(2026, 12, 27))
    assert len(first) == 1 and second == []
    assert (await client.get("/wallet", headers=auth(tok))).json()["balance"] == 100_000_00


async def test_bulk_disbursement_throughput_and_no_n_plus_one(world, client, query_counter):
    """NFR: >= 8,000 payments/minute. Seeds pensioners directly, then times a run."""
    import uuid
    from datetime import date, timedelta

    from sqlalchemy import insert

    from app.core.security import utcnow
    from app.modules.identity.models import Pensioner, User

    n = 3000
    pfa = await world.pfa(fund_kobo=n * 100_000_00)
    _, maker = await world.staff("PFA_ADMIN", pfa)
    _, checker = await world.staff("PFA_ADMIN", pfa)
    users, pens, wallets = [], [], []
    for i in range(n):
        uid, pid = uuid.uuid4(), uuid.uuid4()
        users.append({"id": uid, "phone": f"+234705{i:07d}", "full_name": "P", "password_hash": "x",
                      "role": "PENSIONER", "pfa_id": uuid.UUID(pfa)})
        pens.append({"id": pid, "pfa_id": uuid.UUID(pfa), "user_id": uid, "rsa_pin": f"PEN{900000000000 + i}",
                     "first_name": "Bulk", "last_name": f"P{i}", "date_of_birth": date(1955, 1, 1),
                     "contact_phone": "+2348030000000", "nin_encrypted": "x", "nin_hash": uuid.uuid4().hex * 2,
                     "monthly_pension_kobo": 100_000_00, "status": "ACTIVE", "kyc_status": "VERIFIED",
                     "liveness_valid_until": utcnow() + timedelta(days=100)})
        wallets.append({"id": uuid.uuid4(), "kind": "PENSIONER_WALLET", "pensioner_id": pid, "balance": 0,
                        "status": "ACTIVE", "currency": "NGN"})
    async with SessionFactory() as s:
        await s.execute(insert(User), users)
        await s.execute(insert(Pensioner), pens)
        await s.execute(insert(Account), wallets)
        await s.commit()

    run = (await client.post("/admin/disbursements/runs", headers=auth(maker), json={"period": "2026-11"})).json()
    await client.post(f"/admin/disbursements/runs/{run['id']}/approve", headers=auth(checker))
    query_counter["n"] = 0
    t0 = time.perf_counter()
    done = (await client.post(f"/admin/disbursements/runs/{run['id']}/execute", headers=auth(checker))).json()
    elapsed = time.perf_counter() - t0
    per_minute = n / elapsed * 60
    print(f"\n  disbursed {n} payments in {elapsed:.2f}s -> {per_minute:,.0f}/min, {query_counter['n']} SQL statements")
    assert done["paid_count"] == n
    assert per_minute >= 8000
    # Query count grows with chunks (n/500), not with payments: proves no N+1.
    assert query_counter["n"] < 200
    assert await ledger_is_balanced()
