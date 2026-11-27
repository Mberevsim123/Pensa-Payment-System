import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from . import db


def now():
    return datetime.now(timezone.utc)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="merchant")
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)

    def set_password(self, value):
        self.password_hash = generate_password_hash(value, method="scrypt")

    def verify_password(self, value):
        return check_password_hash(self.password_hash, value)


class TrustedTransaction(db.Model):
    recipient_user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(80), unique=True, nullable=False, index=True)
    amount_minor = db.Column(db.BigInteger, nullable=False)
    status = db.Column(db.String(20), nullable=False)
    source = db.Column(db.String(80), nullable=False)
    external_event_id = db.Column(db.String(100), unique=True, nullable=False)
    recorded_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    __table_args__ = (CheckConstraint("amount_minor > 0", name="ck_transaction_amount_positive"),)


class Alert(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    user = db.relationship("User")
    message_redacted = db.Column(db.Text, nullable=False)
    sender = db.Column(db.String(80), nullable=False)
    expected_amount_minor = db.Column(db.BigInteger, nullable=False)
    reference = db.Column(db.String(80), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class Verification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    alert_id = db.Column(db.String(36), db.ForeignKey("alert.id"), nullable=False, unique=True)
    alert = db.relationship("Alert", backref=db.backref("verification", uselist=False))
    state = db.Column(db.String(24), nullable=False)
    reason = db.Column(db.String(255), nullable=False)
    reference_match = db.Column(db.Boolean, nullable=False, default=False)
    amount_match = db.Column(db.Boolean, nullable=False, default=False)
    risk_score = db.Column(db.Float, nullable=True)
    model_version = db.Column(db.String(80), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class AuditEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    alert_id = db.Column(db.String(36), db.ForeignKey("alert.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    event_type = db.Column(db.String(40), nullable=False)
    detail = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class FeedEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(100), unique=True, nullable=False)
    received_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
