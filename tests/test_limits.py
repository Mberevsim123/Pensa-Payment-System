from fraud_alert import create_app, db


def test_login_rate_limit_is_enforced(tmp_path):
    app = create_app(dict(TESTING=True, SECRET_KEY="rate-limit-test", RATELIMIT_ENABLED=True,
                          RATELIMIT_STORAGE_URI="memory://", SQLALCHEMY_DATABASE_URI="sqlite://"))
    with app.app_context():
        db.create_all()
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            token = session["csrf_token"]
        for _ in range(8):
            assert client.post("/login", data={"username": "absent", "password": "incorrect", "csrf_token": token}).status_code == 200
        assert client.post("/login", data={"csrf_token": token}).status_code == 429
        db.session.remove()
        db.drop_all()
