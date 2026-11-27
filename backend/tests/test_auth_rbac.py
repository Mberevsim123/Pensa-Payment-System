from datetime import date

from tests.conftest import PASSWORD, auth


async def test_register_matches_enrolment_and_opens_wallet(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin)
    token = await world.register(p, live=False, with_pin=False)
    me = (await client.get("/auth/me", headers=auth(token))).json()
    assert me["role"] == "PENSIONER" and me["pensioner"]["kyc_status"] == "VERIFIED"
    assert "payout:create_own" in me["permissions"] and "run:approve" not in me["permissions"]
    wallet = (await client.get("/wallet", headers=auth(token))).json()
    assert wallet["balance"] == 0 and wallet["liveness_required"] is True


async def test_register_rejects_unknown_or_mismatched_identity_with_same_message(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin)
    body = {"id_type": "NIN", "id_number": p["nin"], "date_of_birth": "1960-01-01", "phone": "08031112222",
            "password": PASSWORD}
    wrong_dob = await client.post("/auth/register", json=body)
    unknown = await client.post("/auth/register", json={**body, "id_number": "55555555555"})
    assert wrong_dob.status_code == unknown.status_code == 422
    assert wrong_dob.json()["error"]["message"] == unknown.json()["error"]["message"]  # no identity probing


async def test_cannot_register_same_pension_record_twice(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin)
    await world.register(p, live=False, with_pin=False)
    r = await client.post("/auth/register", json={"id_type": "NIN", "id_number": p["nin"],
                                                  "date_of_birth": p["dob"], "phone": "08035550000",
                                                  "password": PASSWORD})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_registered"


async def test_login_lockout_after_repeated_failures(world, client):
    await world.sysadmin()
    for _ in range(5):
        r = await client.post("/auth/login", json={"identifier": "root@test.ng", "password": "wrong-pass1"})
        assert r.status_code == 401
    r = await client.post("/auth/login", json={"identifier": "root@test.ng", "password": PASSWORD})
    assert r.status_code == 401 and r.json()["error"]["code"] == "account_locked"


async def test_refresh_rotation_and_reuse_detection(world, client):
    await world.sysadmin()
    t1 = (await client.post("/auth/login", json={"identifier": "root@test.ng", "password": PASSWORD})).json()
    t2 = (await client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})).json()
    assert t2["refresh_token"] != t1["refresh_token"]
    # Replaying the old token revokes the whole family, including the new token.
    replay = await client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert replay.status_code == 401 and replay.json()["error"]["code"] == "session_revoked"
    r = await client.post("/auth/refresh", json={"refresh_token": t2["refresh_token"]})
    assert r.status_code == 401


async def test_rbac_and_pfa_scoping(world, client):
    pfa_a, pfa_b = await world.pfa("PFAA"), await world.pfa("PFAB")
    _, admin_a = await world.staff("PFA_ADMIN", pfa_a)
    _, admin_b = await world.staff("PFA_ADMIN", pfa_b)
    _, pencom = await world.staff("PENCOM_OFFICIAL")
    p = await world.enroll(admin_a)
    pensioner = await world.register(p, live=False, with_pin=False)

    assert (await client.get("/admin/dashboard")).status_code == 401
    assert (await client.get("/admin/dashboard", headers=auth(pensioner))).status_code == 403
    assert (await client.get("/wallet", headers=auth(admin_a))).status_code == 403
    # PFA admins only see their own PFA's pensioners; PenCom sees all.
    assert (await client.get(f"/admin/pensioners/{p['id']}", headers=auth(admin_b))).status_code == 403
    assert (await client.get(f"/admin/pensioners/{p['id']}", headers=auth(pencom))).status_code == 200
    lst = (await client.get("/admin/pensioners", headers=auth(admin_b))).json()
    assert lst["items"] == []
    # PenCom can read audit; PFA admins cannot. Sysadmins cannot approve runs (separation of duties).
    assert (await client.get("/admin/audit", headers=auth(pencom))).status_code == 200
    assert (await client.get("/admin/audit", headers=auth(admin_a))).status_code == 403
    root = await world.sysadmin()
    run = await client.post("/admin/disbursements/runs", headers=auth(admin_a), json={"period": "2026-11"})
    assert (await client.post(f"/admin/disbursements/runs/{run.json()['id']}/approve",
                              headers=auth(root))).status_code == 403


async def test_sensitive_fields_encrypted_at_rest_and_masked(world, client):
    from sqlalchemy import select

    from app.db.session import SessionFactory
    from app.modules.identity.models import Pensioner

    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin)
    assert p["nin_masked"].endswith(p["nin"][-4:]) and p["nin_masked"].startswith("*******")
    async with SessionFactory() as s:
        row = await s.scalar(select(Pensioner).where(Pensioner.rsa_pin == p["rsa_pin"]))
    assert p["nin"] not in row.nin_encrypted and len(row.nin_hash) == 64


async def test_weak_pin_and_validation_errors(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin, dob=date(1950, 1, 1))
    token = await world.register(p, live=False, with_pin=False)
    r = await client.put("/auth/pin", headers=auth(token), json={"password": PASSWORD, "pin": "1234"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


async def test_rate_limit_on_login(world, client):
    await world.sysadmin()
    codes = []
    for _ in range(12):
        r = await client.post("/auth/login", headers={"x-test-ratelimit": "1"},
                              json={"identifier": "nobody@test.ng", "password": "x"})
        codes.append(r.status_code)
    assert 429 in codes and r.headers.get("retry-after")


async def test_phone_password_signup_does_not_claim_pension_record(world, client):
    pfa = await world.pfa()
    _, admin = await world.staff("PFA_ADMIN", pfa)
    p = await world.enroll(admin)
    phone = p["contact_phone"]
    response = await client.post("/auth/register", json={"phone": phone, "password": PASSWORD})
    assert response.status_code == 201
    token = response.json()["access_token"]
    me = (await client.get("/auth/me", headers=auth(token))).json()
    assert me["pensioner"] is None
    assert (await client.get("/wallet", headers=auth(token))).status_code == 404
    login = await client.post("/auth/login", json={"identifier": phone, "password": PASSWORD})
    assert login.status_code == 200
    duplicate = await client.post("/auth/register", json={"phone": phone, "password": PASSWORD})
    assert duplicate.status_code == 409


async def test_logout_immediately_revokes_access_token(world, client):
    await world.sysadmin()
    token = (await client.post('/auth/login', json={'identifier': 'root@test.ng', 'password': PASSWORD})).json()['access_token']
    assert (await client.get('/auth/me', headers=auth(token))).status_code == 200
    assert (await client.post('/auth/logout', headers=auth(token))).status_code == 204
    assert (await client.get('/auth/me', headers=auth(token))).status_code == 401
