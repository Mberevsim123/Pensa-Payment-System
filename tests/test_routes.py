import hashlib
import hmac
import json
import time

from fraud_alert import db
from fraud_alert.models import Alert, Verification, TrustedTransaction


def submit(client, token, message, amount="1500.00"):
    return client.post("/api/v1/alerts", json={"sender": "BANK", "message": message, "expected_amount": amount},
                       headers={"X-CSRF-Token": token})


def test_confirmed_and_audited(authenticated, app):
    client, token = authenticated
    res = submit(client, token, "NGN 1,500.00 received Ref: REF20260001")
    assert res.status_code == 201 and res.json["state"] == "CONFIRMED"
    detail = client.get("/api/v1/alerts/" + res.json["id"])
    assert detail.json["amount_match"] is True
    with app.app_context():
        alert = db.session.get(Alert, res.json["id"])
        assert alert.verification.state == "CONFIRMED"


def test_fake_alert_and_duplicate(authenticated):
    client, token = authenticated
    assert submit(client, token, "NGN 1,500.00 Ref: FAKE20260001").json["state"] == "UNVERIFIED"
    assert submit(client, token, "NGN 1,500.00 Ref: REF20260001").json["state"] == "CONFIRMED"
    assert submit(client, token, "NGN 1,500.00 Ref: REF20260001").json["state"] == "REVIEW"
    assert submit(client, token, "NGN 9,000.00 Ref: REF20260001").json["state"] == "SUSPICIOUS"


def test_auth_csrf_and_object_ownership(authenticated):
    client, token = authenticated
    assert client.post("/api/v1/alerts", json={}).status_code == 400
    item = submit(client, token, "NGN 1,500.00 Ref: REF20260001").json["id"]
    client.post("/logout", data={"csrf_token": token})
    client.get("/login")
    with client.session_transaction() as sess: token = sess["csrf_token"]
    client.post("/login", data={"username": "other", "password": "a-long-test-password", "csrf_token": token})
    assert client.get("/api/v1/alerts/" + item).status_code == 404


def test_register_creates_account_and_signs_in(client):
    client.get("/register")
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    res = client.post("/register", data={
        "username": "new_merchant",
        "password": "a-long-test-password",
        "confirm_password": "a-long-test-password",
        "csrf_token": token,
    })
    assert res.status_code == 302
    assert res.headers["Location"] == "/"
    dashboard = client.get("/")
    assert b"Verify a payment alert" in dashboard.data


def test_register_rejects_duplicate_and_password_mismatch(client):
    client.get("/register")
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    mismatch = client.post("/register", data={
        "username": "another_merchant",
        "password": "a-long-test-password",
        "confirm_password": "different-password",
        "csrf_token": token,
    })
    assert mismatch.status_code == 400
    assert b"Passwords do not match" in mismatch.data
    duplicate = client.post("/register", data={
        "username": "merchant",
        "password": "a-long-test-password",
        "confirm_password": "a-long-test-password",
        "csrf_token": token,
    })
    assert duplicate.status_code == 409
    assert b"already registered" in duplicate.data


def test_auth_pages_include_password_visibility_controls(client):
    login = client.get("/login")
    register = client.get("/register")
    assert b"/static/app.js" in login.data
    assert b"data-password-toggle=\"login-password\"" in login.data
    assert b"data-password-toggle=\"register-password\"" in register.data
    assert b"data-password-toggle=\"register-confirm-password\"" in register.data


def test_signed_feed_replay_and_bad_signature(client, app):
    payload = {"event_id": "bank-event-001", "reference": "NEW20260001", "amount": "42.00", "status": "confirmed", "source": "test-bank"}
    raw = json.dumps(payload).encode()
    ts = str(int(time.time()))
    signature = hmac.new(b"test-feed-secret", ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    headers = {"X-Feed-Timestamp": ts, "X-Feed-Signature": signature, "Content-Type": "application/json"}
    assert client.post("/api/v1/trusted-transactions", data=raw, headers={**headers, "X-Feed-Signature": "bad"}).status_code == 401
    assert client.post("/api/v1/trusted-transactions", data=raw, headers=headers).status_code == 202
    assert client.post("/api/v1/trusted-transactions", data=raw, headers=headers).json["status"] == "duplicate"
    with app.app_context():
        assert db.session.query(TrustedTransaction).filter_by(reference="NEW20260001").count() == 1


def test_provider_reversal_flags_previous_confirmation(authenticated, app):
    client, token = authenticated
    item = submit(client, token, "NGN 1,500.00 Ref: REF20260001").json
    assert item["state"] == "CONFIRMED"
    payload = {"event_id": "bank-reversal-001", "reference": "REF20260001", "amount": "1500.00", "status": "reversed", "source": "test-bank"}
    raw = json.dumps(payload).encode()
    ts = str(int(time.time()))
    sig = hmac.new(b"test-feed-secret", ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    response = client.post("/api/v1/trusted-transactions", data=raw,
                           headers={"X-Feed-Timestamp": ts, "X-Feed-Signature": sig, "Content-Type": "application/json"})
    assert response.status_code == 202
    assert client.get("/api/v1/alerts/" + item["id"]).json["state"] == "REVIEW"


def signed_event(client, payload, **overrides):
    payload = {**payload, **overrides} if isinstance(payload, dict) else payload
    raw = json.dumps(payload).encode()
    ts = str(int(time.time()))
    signature = hmac.new(b"test-feed-secret", ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return client.post("/api/v1/trusted-transactions", data=raw, headers={
        "X-Feed-Timestamp": ts, "X-Feed-Signature": signature, "Content-Type": "application/json"})


def test_non_object_json_is_controlled(authenticated):
    client, token = authenticated
    for payload in [[1], "text", 7, True]:
        assert client.post("/api/v1/alerts", json=payload, headers={"X-CSRF-Token": token}).status_code == 400
        assert signed_event(client, payload).status_code == 400


def test_unicode_security_headers_do_not_crash(authenticated):
    client, token = authenticated
    assert client.post("/api/v1/alerts", json={}, headers={"X-CSRF-Token": "é"}).status_code == 400
    assert client.post("/api/v1/trusted-transactions", json={}, headers={
        "X-Feed-Timestamp": str(int(time.time())), "X-Feed-Signature": "é"}).status_code == 401


def test_feed_rejects_invalid_fields_and_old_timestamp(client):
    payload = dict(event_id="event-01", reference="NEW20260001", amount="1500", status="confirmed", source="test-bank")
    for change in [dict(source=None), dict(event_id=None), dict(reference="bad ref"), dict(amount="Infinity"), dict(amount="1,50")]:
        assert signed_event(client, payload, **change).status_code == 400
    assert client.post("/api/v1/trusted-transactions", json=payload, headers={"X-Feed-Timestamp": "0"}).status_code == 401


def test_feed_reversal_cannot_be_undone_by_delayed_confirmation(client):
    payload = dict(event_id="reverse-01", reference="REF20260001", amount="1500", status="reversed", source="test-bank")
    assert signed_event(client, payload).status_code == 202
    assert signed_event(client, payload, event_id="late-confirm-01", status="confirmed").status_code == 409
    with client.application.app_context():
        assert db.session.query(TrustedTransaction).filter_by(reference="REF20260001").one().status == "reversed"


def test_feed_pending_does_not_downgrade_confirmed(client):
    payload = dict(event_id="late-pending-01", reference="REF20260001", amount="1500", status="pending", source="test-bank")
    assert signed_event(client, payload).status_code == 409


def test_corrupt_model_requires_review_and_fails_readiness(authenticated, app, tmp_path):
    client, token = authenticated
    path = tmp_path / "broken.joblib"
    path.write_bytes(b"broken model")
    app.config.update(APP_ENV="production", MODEL_PATH=str(path))
    response = submit(client, token, "NGN 1500 Ref: REF20260001")
    assert response.status_code == 201
    assert response.json["state"] == "REVIEW"
    assert client.get("/health/ready").status_code == 503


def test_browser_pages_and_headers(authenticated):
    client, token = authenticated
    item = submit(client, token, "NGN 1500 Ref: REF20260001").json["id"]
    for url in ["/", "/history", "/alerts/" + item, "/static/app.js", "/static/style.css", "/health/live", "/health/ready"]:
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_payment_for_other_recipient_is_never_confirmed(authenticated):
    client, token = authenticated
    payload = dict(event_id="recipient-event-01", reference="BOUND20260001", amount="1500", status="confirmed", source="test-bank", recipient_username="other")
    assert signed_event(client, payload).status_code == 202
    response = submit(client, token, "NGN 1500 Ref: BOUND20260001")
    assert response.json["state"] == "SUSPICIOUS"
    assert signed_event(client, payload, event_id="recipient-change-01", recipient_username="merchant").status_code == 409


def test_production_feed_requires_recipient(client, app):
    app.config["APP_ENV"] = "production"
    payload = dict(event_id="recipient-event-02", reference="BOUND20260002", amount="1500", status="confirmed", source="test-bank")
    assert signed_event(client, payload).status_code == 400
    assert signed_event(client, payload, recipient_username="missing").status_code == 400
    assert signed_event(client, payload, recipient_username="merchant").status_code == 202


def test_production_unbound_record_requires_review(authenticated, app, monkeypatch):
    client, token = authenticated
    app.config["APP_ENV"] = "production"
    monkeypatch.setattr("fraud_alert.routes.score", lambda vector: (0.01, "test-model"))
    assert submit(client, token, "NGN 1500 Ref: REF20260001").json["state"] == "REVIEW"


def test_production_bound_record_can_confirm(authenticated, app, monkeypatch):
    client, token = authenticated
    app.config["APP_ENV"] = "production"
    monkeypatch.setattr("fraud_alert.routes.score", lambda vector: (0.01, "test-model"))
    payload = dict(event_id="recipient-event-03", reference="BOUND20260003", amount="1500", status="confirmed", source="test-bank", recipient_username="merchant")
    assert signed_event(client, payload).status_code == 202
    assert submit(client, token, "NGN 1500 Ref: BOUND20260003").json["state"] == "CONFIRMED"


def test_feed_can_bind_legacy_record_to_verified_recipient(client, app):
    payload = dict(event_id="legacy-bind-01", reference="REF20260001", amount="1500", status="confirmed", source="test-bank", recipient_username="merchant")
    assert signed_event(client, payload).status_code == 202
    with app.app_context():
        assert db.session.query(TrustedTransaction).filter_by(reference="REF20260001").one().recipient_user_id is not None


def test_another_merchants_submission_does_not_block_recipient(authenticated, app):
    client, token = authenticated
    assert submit(client, token, "NGN 1500 Ref: BOUND20260004").json["state"] == "UNVERIFIED"
    payload = dict(event_id="bound-owner-04", reference="BOUND20260004", amount="1500", status="confirmed", source="test-bank", recipient_username="other")
    assert signed_event(client, payload).status_code == 202
    client.post("/logout", data={"csrf_token": token})
    client.get("/login")
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    client.post("/login", data={"username": "other", "password": "a-long-test-password", "csrf_token": token})
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    assert submit(client, token, "NGN 1500 Ref: BOUND20260004").json["state"] == "CONFIRMED"


def test_database_failure_returns_controlled_service_error(authenticated, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    client, token = authenticated

    def fail_commit():
        raise SQLAlchemyError("simulated storage failure")

    monkeypatch.setattr(db.session, "commit", fail_commit)
    response = submit(client, token, "NGN 1500 Ref: REF20260001")
    assert response.status_code == 503
    assert "Do not release goods" in response.json["error"]


def test_missing_model_in_production_fails_readiness_and_requires_review(authenticated, app):
    client, token = authenticated
    app.config["APP_ENV"] = "production"
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 503
    assert submit(client, token, "NGN 1500 Ref: REF20260001").json["state"] == "REVIEW"
