import os
from pathlib import Path

from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError

db = SQLAlchemy()
migrate = Migrate()
limiter = Limiter(key_func=get_remote_address, default_limits=["120 per minute"])


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    env = os.getenv("APP_ENV", "development")
    secret = os.getenv("SECRET_KEY", "development-only-change-me")
    feed_secret = os.getenv("TRUSTED_FEED_SECRET", "")
    app.config.update(
        APP_ENV=env,
        SECRET_KEY=secret,
        SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL", "sqlite:///fraud_alert.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=int(os.getenv("MAX_CONTENT_LENGTH", str(32 * 1024))),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", str(env == "production")).lower() == "true",
        SESSION_COOKIE_SAMESITE="Lax",
        TRUSTED_FEED_SECRET=feed_secret,
        TRUSTED_FEED_MAX_SKEW_SECONDS=int(os.getenv("TRUSTED_FEED_MAX_SKEW_SECONDS", "300")),
        MODEL_PATH=os.getenv("MODEL_PATH", str(Path(app.instance_path) / "fraud_model.joblib")),
        RATELIMIT_STORAGE_URI=os.getenv("RATE_LIMIT_STORAGE_URI", "memory://"),
    )
    if config:
        app.config.update(config)
    app.config["APP_ENV"] = app.config["APP_ENV"].strip().lower()
    if app.config["APP_ENV"] == "production":
        secret, feed_secret = app.config["SECRET_KEY"], app.config["TRUSTED_FEED_SECRET"]
        if (not isinstance(secret, str) or not isinstance(feed_secret, str)
                or min(len(secret), len(feed_secret)) < 32 or secret == feed_secret
                or any("replace-with" in value or "development-only" in value for value in (secret, feed_secret))):
            raise RuntimeError("Production requires distinct, strong SECRET_KEY and TRUSTED_FEED_SECRET")
        if (not app.config["RATELIMIT_STORAGE_URI"] or app.config["RATELIMIT_STORAGE_URI"].startswith("memory:")
                or not app.config.get("RATELIMIT_ENABLED", True)):
            raise RuntimeError("Production requires enabled, shared rate-limit storage, such as Redis")
        if not app.config["SESSION_COOKIE_SECURE"] or app.config.get("DEBUG") or app.config.get("TESTING"):
            raise RuntimeError("Production requires secure cookies with debug and testing disabled")
    db.init_app(app)
    migrate.init_app(app, db)
    limiter.init_app(app)

    from . import models  # noqa: F401 - populate migration metadata
    from .routes import bp
    app.register_blueprint(bp)
    from .commands import register_commands
    register_commands(app)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'"
        )
        if request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.errorhandler(SQLAlchemyError)
    def database_unavailable(error):
        db.session.rollback()
        app.logger.exception("Database operation failed")
        return jsonify(error="Verification storage is unavailable; retry later. Do not release goods."), 503

    @app.errorhandler(429)
    def limited(error):
        return jsonify(error="Rate limit exceeded"), 429

    return app
