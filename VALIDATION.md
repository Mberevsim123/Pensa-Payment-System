# Validation and production status

Reviewed on 2 November 2026. The application has been hardened and regression-tested. It is **not yet cleared for production payment authorization**, and its real-world fraud detection accuracy is not established.

## Verified locally

- Automated regression suite: **67 passed** (`.venv/bin/python -m pytest -q`, 22.31 seconds). Covers authentication, CSRF, ownership, registration, browser page rendering and static assets, login throttling, parsing, money validation, signed-feed authentication, replay, reversals, recipient binding, duplicate checks, audit persistence, model failure, database failure and health responses.
- Migration upgrade, downgrade, re-upgrade and model/schema consistency pass against isolated SQLite databases.
- Installed dependencies pass `python -m pip check`. This checks dependency compatibility, not security vulnerabilities.
- Python compilation and `python -m gunicorn --check-config wsgi:app` pass. The Gunicorn check validates import/configuration; no network deployment or worker load test was performed.
- Existing local SQLite schema was compared with the initial migration before stamping. A SQLite backup was made at `instance/fraud_alert.db.backup-20261102T153510Z`, then migration `b128aef23190` was applied. Schema consistency and local readiness (HTTP 200) passed. Existing records and merchant data were preserved; existing payment records have no recipient binding until a verified provider event supplies it.
- The moved virtual environment contains stale executable launchers. Use `.venv/bin/python -m flask`, `.venv/bin/python -m pytest`, and `.venv/bin/python -m gunicorn`, or recreate it before deployment.

## Changes made

- Reject invalid currency grouping, non-finite values, numeric suffixes and ambiguous messages with multiple amounts or references. Detect explicit USSD codes. Unknown or ambiguous messages never establish payment confirmation.
- Reject malformed API/feed JSON and Unicode security tokens with controlled client errors.
- Validate effective production settings after configuration overrides: distinct strong secrets, secure cookies, enabled shared rate limiting, and debug/testing disabled. Refuse production use of the development runner.
- Bind trusted transactions to recipients. Production feed events require a verified `recipient_username`; a different recipient produces `SUSPICIOUS`, and legacy unbound records require `REVIEW`. Recipient bindings cannot be reassigned. Duplicate alert checks are scoped to the submitting merchant so another account cannot force the recipient into duplicate review.
- Prevent delayed feed events from restoring reversed transactions or moving confirmed transactions back to pending. Serialize existing-record updates with database row locks where supported. Concurrent uniqueness conflicts return a retry response unless the event ID is already recorded.
- Reject invalid model schemas, versions, classes, incompatible scikit-learn versions and non-finite/out-of-range probabilities. Resolve probability by the fraud class label. Model errors and missing/synthetic models require manual review in production; readiness reports failure. Database errors return a controlled HTTP 503.
- Reject nonbinary training data and insufficient class examples. CSV-trained models are named `-trained`, rather than implying independent validation.
- Add a recipient migration, deployment dependency manifest, and production instructions in README.md.

## Required before production release

1. **Authoritative feed integration:** an approved bank/payment-provider adapter must verify incoming credit settlement, currency, recipient identity and reversal semantics. The application cannot authenticate a copied SMS. Recipient usernames must be derived from the provider's verified beneficiary mapping, never customer input. Reconcile legacy records before relying on them.
2. **Measured detection quality:** obtain lawful, representative labeled transactions with realistic fraud and legitimate examples. Evaluate on a separate temporal/merchant holdout, report fraud precision, recall, false-positive and false-negative rates at the deployed threshold (currently 0.75), and approve operating thresholds before activation. Synthetic training and these unit tests cannot establish a percentage accuracy claim. Monitor drift and review outcomes after release.
3. **Event ordering and freshness:** terminal reversal protection is implemented, but feed events have no provider sequence number or settlement age. Define provider sequencing, maximum acceptable payment age, reconciliation, secret rotation and outage/freshness monitoring. A later correction of a reversed transaction needs an explicit reconciled workflow; this feed deliberately rejects it.
4. **Deployment validation:** provision HTTPS, PostgreSQL, shared Redis, and a controlled model artifact with pinned training/runtime dependency versions. Install and verify `requirements-prod.txt` in a fresh environment. Test actual multiworker concurrency (including simultaneous checks/reversals), throughput, latency and recovery on that infrastructure. SQLite tests do not prove PostgreSQL row-lock behavior or production performance. Readiness checks database/model usability; Redis reachability and provider freshness need separate monitoring.
5. **Operations and security:** run a current dependency vulnerability audit and deployment security review; verify proxy/client-IP handling, rate limits, backups/restoration, data retention, monitoring and incident response. No external security certification, real provider test, browser automation, production dependency installation or live deployment was performed in this review.

Use a production WSGI server as required by [Flask's deployment documentation](https://flask.palletsprojects.com/en/stable/deploying/). Load only trusted local model artifacts with matching dependency versions, following [scikit-learn's persistence documentation](https://scikit-learn.org/stable/model_persistence.html).
