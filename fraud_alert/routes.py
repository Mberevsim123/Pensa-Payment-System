import hashlib
import hmac
import re
import secrets
import time
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from . import db, limiter
from .classifier import score, score as model_score, ModelUnavailable
from .engine import Decision, decide, features, money_minor, parse_alert, redact
from .models import Alert, AuditEvent, FeedEvent, TrustedTransaction, User, Verification

bp = Blueprint("main", __name__)
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,80}$")


@bp.before_app_request
def load_user_and_csrf():
    g.user = db.session.get(User, session.get("user_id")) if session.get("user_id") else None
    if g.user and not g.user.active:
        session.clear()
        g.user = None
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.endpoint != "main.trusted_feed":
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        if not sent or not hmac.compare_digest(sent.encode(), session.get("csrf_token", "").encode()):
            abort(400, "Invalid CSRF token")


@bp.app_context_processor
def template_context():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return {"csrf_token": session["csrf_token"], "user": g.get("user")}


def require_user():
    if not g.user:
        abort(401, "Sign in required")


def valid_username(value):
    return bool(USERNAME_RE.fullmatch(value))


@bp.get("/health/live")
@limiter.exempt
def live():
    return jsonify(status="ok")


@bp.get("/health/ready")
def ready():
    try:
        db.session.execute(select(User.id).limit(1))
        if current_app.config["APP_ENV"] == "production":
            model_path = Path(current_app.config["MODEL_PATH"])
            model_health, _ = (
                model_score([1, 1, 1, 1, 1, 0, 0, 0, 0])
                if model_path.is_file()
                else (None, None)
            )
            if model_health is None:
                return jsonify(status="model_unavailable"), 503
        return jsonify(status="ok")
    except (SQLAlchemyError, ModelUnavailable):
        return jsonify(status="unavailable"), 503


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("8 per minute", methods=["POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        user = db.session.scalar(select(User).where(User.username == username))
        if user and user.active and user.verify_password(password):
            session.clear()
            session["user_id"] = user.id
            session["csrf_token"] = secrets.token_urlsafe(32)
            return redirect(url_for("main.dashboard"))
        flash("Invalid credentials", "error")
    return render_template("login.html")


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit("8 per minute", methods=["POST"])
def register():
    if g.user:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        if not valid_username(username):
            flash("Username must be 3 to 80 characters and use only letters, numbers, dots, hyphens, or underscores.", "error")
            return render_template("register.html"), 400
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("register.html"), 400
        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return render_template("register.html"), 400
        if db.session.scalar(select(User.id).where(User.username == username)):
            flash("That username is already registered.", "error")
            return render_template("register.html"), 409
        user = User(username=username, role="merchant")
        user.set_password(password)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That username is already registered.", "error")
            return render_template("register.html"), 409
        session.clear()
        session["user_id"] = user.id
        session["csrf_token"] = secrets.token_urlsafe(32)
        flash("Account created successfully.", "success")
        return redirect(url_for("main.dashboard"))
    return render_template("register.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/")
def dashboard():
    if not g.user:
        return redirect(url_for("main.login"))
    records = db.session.scalars(select(Alert).where(Alert.user_id == g.user.id).order_by(Alert.created_at.desc()).limit(10)).all()
    return render_template("dashboard.html", records=records)


def submit_alert(payload):
    require_user()
    if not isinstance(payload, dict) and not hasattr(payload, "getlist"):
        raise ValueError("Expected a JSON object")
    message = payload.get("message", "")
    sender = str(payload.get("sender", ""))[:80].strip()
    expected = money_minor(payload.get("expected_amount"))
    parsed = parse_alert(message)
    duplicate = False
    transaction = None
    unavailable = False
    if parsed.reference:
        try:
            transaction = db.session.scalar(select(TrustedTransaction).where(TrustedTransaction.reference == parsed.reference).with_for_update())
            duplicate = db.session.scalar(select(Alert.id).where(Alert.reference == parsed.reference, Alert.user_id == g.user.id).limit(1)) is not None
        except SQLAlchemyError:
            db.session.rollback()
            unavailable = True
    vector = features(parsed, expected, transaction, duplicate, sender)
    try:
        risk, version = score(vector)
    except ModelUnavailable:
        risk, version = None, None
    if unavailable:
        decision = Decision("UNAVAILABLE", "Trusted transaction verification is unavailable. Confirm directly with the bank.", False, False)
    else:
        decision = decide(parsed, expected, transaction, risk)
    if current_app.config["APP_ENV"] == "production" and risk is None and decision.state == "CONFIRMED":
        decision = Decision("REVIEW", "Trusted record matches, but fraud scoring is unavailable. Manual review required.", True, True)
    if transaction is not None and transaction.recipient_user_id is not None and transaction.recipient_user_id != g.user.id:
        decision = Decision("SUSPICIOUS", "The trusted payment belongs to a different recipient.", False, False)
    elif (current_app.config["APP_ENV"] == "production" and transaction is not None
          and transaction.recipient_user_id is None and decision.state == "CONFIRMED"):
        decision = Decision("REVIEW", "The trusted record has no verified recipient. Confirm receipt directly with the provider.", True, True)
    if duplicate and decision.state == "CONFIRMED":
        decision = Decision("REVIEW", "This reference was previously submitted. Review the original payment before release.", True, True)
    alert = Alert(user_id=g.user.id, message_redacted=redact(message), sender=sender, expected_amount_minor=expected, reference=parsed.reference)
    db.session.add(alert)
    db.session.flush()
    db.session.add(Verification(alert_id=alert.id, state=decision.state, reason=decision.reason,
                                reference_match=decision.reference_match, amount_match=decision.amount_match,
                                risk_score=risk, model_version=version))
    db.session.add(AuditEvent(alert_id=alert.id, actor_id=g.user.id, event_type="verification", detail=decision.state))
    db.session.commit()
    return alert


@bp.post("/alerts")
@limiter.limit("30 per minute")
def create_alert():
    try:
        alert = submit_alert(request.form)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.dashboard"))
    return redirect(url_for("main.alert_detail", alert_id=alert.id))


@bp.post("/api/v1/alerts")
@limiter.limit("30 per minute")
def api_create_alert():
    try:
        alert = submit_alert(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(id=alert.id, state=alert.verification.state, reason=alert.verification.reason,
                   risk_score=alert.verification.risk_score), 201


def owned_alert(alert_id):
    require_user()
    alert = db.session.get(Alert, alert_id)
    if not alert or (alert.user_id != g.user.id and g.user.role != "admin"):
        abort(404)
    return alert


@bp.get("/alerts/<alert_id>")
def alert_detail(alert_id):
    alert = owned_alert(alert_id)
    return render_template("detail.html", alert=alert)


@bp.get("/api/v1/alerts/<alert_id>")
def api_alert_detail(alert_id):
    alert = owned_alert(alert_id)
    v = alert.verification
    return jsonify(id=alert.id, created_at=alert.created_at.isoformat(), sender=alert.sender,
                   reference=alert.reference, expected_amount_minor=alert.expected_amount_minor,
                   state=v.state, reason=v.reason, reference_match=v.reference_match,
                   amount_match=v.amount_match, risk_score=v.risk_score, model_version=v.model_version)


@bp.get("/history")
def history():
    require_user()
    page = max(1, request.args.get("page", 1, type=int))
    query = select(Alert).where(Alert.user_id == g.user.id).order_by(Alert.created_at.desc())
    rows = db.paginate(query, page=page, per_page=20, error_out=False)
    return render_template("history.html", rows=rows)


@bp.post("/api/v1/trusted-transactions")
@limiter.limit("120 per minute")
def trusted_feed():
    secret = current_app.config["TRUSTED_FEED_SECRET"]
    if not secret:
        abort(503, "Trusted feed not configured")
    raw = request.get_data(cache=True)
    if len(raw) > 4096:
        abort(413)
    timestamp = request.headers.get("X-Feed-Timestamp", "")
    signature = request.headers.get("X-Feed-Signature", "")
    try:
        ts = int(timestamp)
    except ValueError:
        abort(401)
    if abs(time.time() - ts) > current_app.config["TRUSTED_FEED_MAX_SKEW_SECONDS"]:
        abort(401)
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        abort(401)
    payload = request.get_json(silent=True) or {}
    try:
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        if any(not isinstance(payload.get(key), str) for key in ("event_id", "reference", "source", "status")):
            raise ValueError("Event identifiers must be strings")
        event_id = str(payload["event_id"]).strip()
        reference = str(payload["reference"]).strip().upper()
        source = str(payload["source"]).strip()
        status = str(payload["status"]).strip().lower()
        amount = money_minor(payload["amount"])
        if not (4 <= len(event_id) <= 100 and re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{3,79}", reference) is not None and len(source) <= 80 and source and status in {"pending", "confirmed", "reversed"}):
            raise ValueError("Invalid trusted event fields")
    except (KeyError, ValueError) as exc:
        return jsonify(error="Invalid trusted event"), 400
    recipient_name = payload.get("recipient_username")
    recipient = None
    if recipient_name is not None:
        if not isinstance(recipient_name, str):
            return jsonify(error="Invalid recipient"), 400
        recipient = db.session.scalar(select(User).where(User.username == recipient_name.strip().lower(), User.active.is_(True)))
        if recipient is None:
            return jsonify(error="Unknown or inactive recipient"), 400
    if current_app.config["APP_ENV"] == "production" and recipient is None:
        return jsonify(error="A verified recipient_username is required"), 400
    if db.session.scalar(select(FeedEvent.id).where(FeedEvent.event_id == event_id)):
        return jsonify(status="duplicate"), 200
    record = db.session.scalar(select(TrustedTransaction).where(TrustedTransaction.reference == reference).with_for_update())
    if record and (record.amount_minor != amount or record.source != source
                   or (record.recipient_user_id is not None and record.recipient_user_id != (recipient.id if recipient else None))):
        return jsonify(error="Conflicting trusted transaction"), 409
    if record and (record.status == "reversed" and status != "reversed"
                   or record.status == "confirmed" and status == "pending"):
        return jsonify(error="Transaction status cannot move backwards; reconcile with the provider"), 409
    if not record:
        record = TrustedTransaction(reference=reference, amount_minor=amount, status=status, source=source, external_event_id=event_id,
                                    recipient_user_id=recipient.id if recipient else None)
        db.session.add(record)
    else:
        if recipient is not None:
            record.recipient_user_id = recipient.id
        record.status = status
        record.external_event_id = event_id
        if status != "confirmed":
            previously_confirmed = db.session.scalars(
                select(Verification).join(Alert, Verification.alert_id == Alert.id)
                .where(Alert.reference == reference, Verification.state == "CONFIRMED")
            ).all()
            for verification in previously_confirmed:
                verification.state = "REVIEW"
                verification.reason = "The trusted transaction status changed; reverify directly with the provider."
                db.session.add(AuditEvent(alert_id=verification.alert_id, actor_id=verification.alert.user_id,
                                          event_type="provider_status_change", detail=status))
    db.session.add(FeedEvent(event_id=event_id))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if db.session.scalar(select(FeedEvent.id).where(FeedEvent.event_id == event_id)):
            return jsonify(status="duplicate"), 200
        return jsonify(error="Concurrent transaction update; retry this event"), 409
    return jsonify(status="accepted"), 202
