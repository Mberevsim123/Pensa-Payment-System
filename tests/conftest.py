import pytest
from fraud_alert import create_app, db
from fraud_alert.models import User, TrustedTransaction


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key", "SQLALCHEMY_DATABASE_URI": "sqlite://",
                      "TRUSTED_FEED_SECRET": "test-feed-secret", "MODEL_PATH": str(tmp_path / "nonexistent.joblib"),
                      "RATELIMIT_ENABLED": False})
    with app.app_context():
        db.create_all()
        user = User(username="merchant", role="merchant")
        user.set_password("a-long-test-password")
        other = User(username="other", role="merchant")
        other.set_password("a-long-test-password")
        db.session.add_all([user, other, TrustedTransaction(reference="REF20260001", amount_minor=150000,
                        status="confirmed", source="test-bank", external_event_id="seed-1")])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def authenticated(client):
    client.get("/login")
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    res = client.post("/login", data={"username": "merchant", "password": "a-long-test-password", "csrf_token": token})
    assert res.status_code == 302
    with client.session_transaction() as sess:
        token = sess["csrf_token"]
    return client, token
