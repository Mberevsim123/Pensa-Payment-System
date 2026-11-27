# Fraud Alert Verification System

A Flask prototype for checking Nigerian bank-alert messages against an independently supplied trusted transaction register, screening suspicious alert and USSD wording, and recording an auditable merchant decision. It implements the functional requirements of the accompanying academic project without pretending that SMS sender labels or a machine-learning score establish settlement.

## What is implemented

| Requirement | Implementation |
| --- | --- |
| FR-01 Parse incoming notifications | Form and JSON endpoint parse amount, reference and USSD indicators; malformed content has a controlled result. |
| FR-02 Reference audit | Reference, expected amount and `confirmed` status must match the trusted register. |
| FR-03 Random Forest | Scikit-learn training command, versioned local model and risk score. A bundled synthetic model is for demonstration only. |
| FR-04 Sender check | Sender metadata and suspicious wording contribute risk signals. Sender ID is not treated as authentication. |
| FR-05 Live reporting | Dashboard and JSON result return confirmed, review, suspicious, unverified or unavailable status. |
| FR-06 Secure logging | Redacted submission, verification outcome and audit event are stored, with owner-based access. |
| FR-07 Error handling | Input validation, controlled provider failure, CSRF and authentication checks. |
| NFR-01, 04, 05 | Latency, held-out accuracy and concurrency are **targets to measure in the actual deployment**; they are not established by the bundled synthetic model. |

## Trust boundary

The trusted register is populated through a signed HTTPS feed at `POST /api/v1/trusted-transactions`. The feed is an integration boundary, not a bank integration. An institution or licensed payment provider must authorize and implement its adapter, validate settlement semantics, operate the signing secret, and reconcile reversals. `seed-demo` creates one **synthetic** record for local use. Never seed a live database or treat the demo record as a real payment.

An alert with no matching trusted record is **UNVERIFIED**. A mismatch or suspicious credential prompt is **SUSPICIOUS**. A record match with high risk or a repeated reference is **REVIEW**. A record match is **CONFIRMED** only when reference, amount and provider status match and no elevated warning applies. Recipient-bound payments must belong to the signed-in merchant; production confirmation additionally requires a verified recipient binding. In production, unavailable model scoring changes an otherwise confirmed decision to **REVIEW**. A provider reversal also changes earlier confirmed checks to **REVIEW** and adds an audit event.

## Local setup

Python 3.12 is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

Load `.env` into the shell with your preferred environment loader, or export its values. For local development, the default SQLite URL works without MySQL. Set a unique `SECRET_KEY` and `TRUSTED_FEED_SECRET` even locally.

```bash
python -m flask --app run:app db upgrade
python -m flask --app run:app seed-demo
python run.py
```

Open `http://127.0.0.1:5000`, choose **Create one** on the sign-in page, and register a local merchant account. `python run.py` also creates missing local SQLite tables for a simple classroom run, but migrations are still the cleaner setup path before using the app. Example text: `NGN 1,500.00 received. Ref: DEMO20260001`; expected amount: `1500.00`. An unknown reference gives an unverified result. The included `models/demo_model.joblib` was trained on simple synthetic features and has no proven real-world detection accuracy.

## Local project notes

This school project is intended to run on localhost with Flask's development server. Keep `APP_ENV=development`, `COOKIE_SECURE=false`, and `RATE_LIMIT_STORAGE_URI=memory://` in local runs unless your supervisor specifically asks you to demonstrate a different setup.

For the database, the default SQLite configuration is enough for classroom testing. Use migrations when changing models:

```bash
python -m flask --app run:app db migrate -m "describe change"
python -m flask --app run:app db upgrade
```

To train a non-demo model, use a labeled CSV with the nine binary columns listed in `fraud_alert/classifier.py` and a `fraud` column:

```bash
python -m flask --app run:app train-model --csv-file /path/to/labeled.csv
```

## Signed provider event

Send JSON such as:

```json
{"event_id":"bank-event-1001","reference":"PAY20260001","amount":"1500.00","status":"confirmed","source":"authorized-provider","recipient_username":"merchant_account"}
```

Set `X-Feed-Timestamp` to current Unix seconds. Set `X-Feed-Signature` to lowercase hexadecimal HMAC-SHA256 of the exact bytes `timestamp + "." + raw_json_body`, keyed by `TRUSTED_FEED_SECRET`. Requests older than five minutes, bad signatures, and altered bodies are rejected. Each `event_id` is idempotent. Production events must include `recipient_username`, mapped by the authorized provider adapter to the merchant receiving the funds. This field must come from the provider’s verified beneficiary mapping, never from customer input. Recipient bindings cannot be reassigned. Legacy records can be bound by a new signed event; unbound records require manual review in production. Reversed transactions cannot be restored by later events; confirmed transactions cannot return to pending. The secret holder is responsible for confirming that its own event source is genuinely authoritative.

## API and browser

- `GET /health/live`, `GET /health/ready` — health checks.
- `POST /api/v1/trusted-transactions` — signed transaction feed.
- `POST /api/v1/alerts` — JSON `{ "sender": "BANK", "message": "NGN 1,500.00 Ref: PAY20260001", "expected_amount": "1500.00" }`; requires a signed-in browser session and `X-CSRF-Token` copied from that session's rendered form. External clients need an approved authentication adapter.
- `GET /api/v1/alerts/<id>` — owner-scoped result.
- Browser routes: `/login`, `/`, `/alerts/<id>`, `/history`, `/logout`.

The current interface accepts merchant-submitted alerts. An SMS gateway or USSD provider must use an authorized integration adapter to automate ingestion; the application does not intercept handset messages, authenticate a USSD session, access bank ledgers by itself, or collect PINs/OTPs.

## Tests and limitations

Run `pytest -q`. Tests cover parsing, strict money handling, trusted matches, unknown references, repeated references, amount mismatches, USSD prompts, CSRF, ownership, HMAC validation and replay. They use SQLite and a fixture provider record. Operational targets in the thesis (under two seconds and above 90% accuracy) need independent measurement on realistic data and infrastructure. The supplied thesis abstract states results but contains no reproducible dataset or logs; this package does not invent them.

The synthetic classifier is intentionally simple. A production decision requires a validated model, a licensed authoritative provider feed, security review, load testing, and operational monitoring. This package is a deployable application foundation, not a certified bank payment verifier.


## Production deployment and release gates

The automated tests verify application behavior; they do not establish real-world fraud accuracy or certify this deployment. See [VALIDATION.md](VALIDATION.md) for the findings and remaining release requirements.

1. Back up the database, install `requirements-prod.txt`, and set `APP_ENV=production`. Use independent random secrets of at least 32 characters, `COOKIE_SECURE=true`, a reachable shared Redis `RATE_LIMIT_STORAGE_URI`, and a production database URL such as `postgresql+psycopg://...`. Use the exact dependency versions validated with your model artifact.
2. Apply migrations with `.venv/bin/python -m flask --app wsgi:app db upgrade` before starting workers. Existing installations created with `db.create_all()` need their schema checked against the initial migration before stamping `ce8a8aa6c3b2` and upgrading. Never blindly stamp an unknown database. Existing records remain unbound until the authorized feed supplies verified recipients.
3. Configure a locally controlled, independently evaluated model using `MODEL_PATH`. Missing, corrupt, incompatible, or synthetic models cannot authorize production confirmation. CSV training validates binary inputs and reports a held-out split; a `-trained` filename does not certify accuracy.
4. Start `.venv/bin/python -m gunicorn --bind 127.0.0.1:8000 --workers 2 --access-logfile - --error-logfile - wsgi:app` behind HTTPS termination. `run.py` refuses production mode. Configure proxy trust only for a known proxy topology; test secure cookies, client IP rate limits and HTTPS headers in that topology.
5. Gate traffic on `/health/ready`, monitor errors and review outcomes, test backup restoration and feed reconciliation, and complete provider integration, PostgreSQL concurrency, and realistic load tests. Readiness checks database and model usability; monitor Redis and feed freshness separately.

Keep model files under deployment control. Do not load user-supplied joblib files. Flask requires a production WSGI server ([deployment documentation](https://flask.palletsprojects.com/en/stable/deploying/)); persisted scikit-learn models require a trusted artifact and matching training/runtime dependency versions ([model persistence documentation](https://scikit-learn.org/stable/model_persistence.html)).

If the project or virtual environment was moved, old command launchers can retain an invalid absolute Python path. Use `python -m flask`, `python -m pytest`, and `python -m gunicorn`, or recreate the virtual environment in its current location.
