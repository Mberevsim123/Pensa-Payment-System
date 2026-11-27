# Pensa — Digital Wallet Integration for Seamless Pension Disbursement

Implementation of the system specified in *Creation of a Digital Wallet Integration for Seamless Pension Disbursement* (Omini Meshack Michael, NSUK, 2026).

```
pensa/
├── backend/   FastAPI + PostgreSQL (async SQLAlchemy 2, Alembic) — the API
├── mobile/    React Native (Expo SDK 58, TypeScript) — pensioner + back-office app
└── docker-compose.yml   Postgres + Redis + API + worker
```

## 1. Run the backend

**With Docker**
```bash
docker compose up --build -d
docker compose exec api python -m app.cli seed     # demo data
open http://localhost:8000/docs                     # interactive API docs
```

**Without Docker** (Python 3.12+, PostgreSQL 14+)
```bash
python3.12 -m venv .venv && source .venv/bin/activate
cd backend
pip install --prefer-binary -r requirements-dev.lock.txt
cp .env.example .env                    # set DATABASE_URL
createdb pensionpay
alembic upgrade head
python -m app.cli seed
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Demo accounts (password `Pensa@2026` for all)
| Role | Sign in with | Notes |
|---|---|---|
| Pensioner | `pensioner@pensa.ng` | PIN `2468`, ₦85,000 already paid in, OPay account linked |
| PFA admin (maker) | `maker@stanbic.ng` | Prepares runs, requests overrides |
| PFA admin (checker) | `checker@stanbic.ng` | Approves the maker's work |
| PenCom official | `officer@pencom.gov.ng` | Level-2 approvals, audit trail |
| System admin | `admin@pensa.ng` | PFAs, staff, pool funding |

To try **self-registration**, use the NIN and date of birth printed at the end of `seed`.

**Sandbox payment rules:** account numbers ending `0000` fail name lookup, `1111` resolve to someone else's name (the link is refused), and `9999` link fine but every transfer fails and is refunded automatically.

### Identity verification (Dojah)
Pensioners sign up by matching their PFA record. A separate, consented NIN/BVN check then runs through Dojah. The mobile app calls only Pensa (`/api/v1/identity/kyc/*`), and only the backend holds the Dojah keys. Pensions are paid and withdrawals allowed only after that check passes.

| Setting | Local | Production |
|---|---|---|
| `IDENTITY_PROVIDER` | `mock` (no network; seeded NIN `12345678915` verifies) | `dojah` |
| `DOJAH_ENVIRONMENT` | `sandbox` | `production` |
| `DOJAH_APP_ID` / `DOJAH_SECRET_KEY` | (empty) or sandbox keys | live keys from your secret manager |

With `ENVIRONMENT=production`, the API refuses to start unless Dojah is configured in production mode and `REDIS_URL` is set. Startup logs and `GET /health` report the active provider and environment, never the keys. Provider calls retry once on network errors and 502/503/504. They are logged with status, outcome and latency only: no NIN, BVN, names or keys. BVN *Validate* returns no date-of-birth evidence, so BVN checks end in `REVIEW_REQUIRED` and the app steers pensioners to NIN. Set `DOJAH_BVN_PRODUCT=full` only if your Dojah account is entitled to BVN Full lookup.

### Tests
```bash
createdb pensionpay_test
../.venv/bin/python -m pytest -q  # 26 tests against real PostgreSQL
```
The tests cover auth (lockout, refresh-token reuse detection), RBAC and PFA scoping, maker-checker at both levels, double-payment prevention, concurrent withdrawals with no overdraw, idempotency, failed-transfer reversal, signed webhooks, append-only audit and ledger tables, hash-chain verification, USSD, rate limiting, query-count (N+1) guards, and a throughput test. One measured run paid 3,000 pensioners at **about 76,000 payments/min using 56 SQL statements**, against the document's target of 8,000/min. The exact rate depends on the machine.

## 2. Run / build the mobile app
```bash
cd mobile
npm install
cp .env.example .env          # EXPO_PUBLIC_API_URL → your backend
npx expo start                # scan with Expo Go, or press "a" for an emulator
npm run typecheck
```
**Android APK:** `npm run build:apk` builds a standalone signed APK for WhatsApp distribution using a public HTTPS API. `npm run build:apk:lan` builds a Wi-Fi test APK. Configure `EXPO_PUBLIC_API_URL` in the matching Expo environment first. See [mobile/BUILDING.md](mobile/BUILDING.md) for setup, local/public URLs, icons, signing, WhatsApp installation and iOS distribution. `npm run bundle` exports Android, iOS and web bundles; those exports are not installable APKs.

The app shows different screens by role. Pensioners get Home, History, Alerts, Me, plus Withdraw, Accounts, Proof-of-life and PIN. Staff get Overview, Runs, Pensioners, plus Approvals and Audit when their permissions allow; their account and sign-out sit behind the avatar in each tab header. A restored session, or a return after 2+ minutes in the background, is unlocked with Face ID / fingerprint / device passcode.

## 3. Architecture

A modular monolith in the shape of the document's five services. Each module has its own models, service (business logic and data access), schemas and router. The modules can be split into separate microservices later without changing their contracts.

| Doc service | Module | Responsibility |
|---|---|---|
| Identity Service | `modules/identity` | Enrolment, NIN/BVN registration, sessions, PIN, liveness, RBAC |
| Wallet Service | `modules/wallet` + `modules/ledger` | Double-entry ledger, linked accounts, withdrawals |
| Disbursement Service | `modules/disbursement` | Monthly runs, scheduler, maker-checker overrides |
| Notification Service | `modules/notifications` | Transactional outbox → SMS / push / in-app |
| Audit Service | `modules/audit` | Append-only, SHA-256 hash-chained log |

**Low coupling:** modules don't call each other for side effects. They publish domain events (`core/events.py`) such as `PensionCredited` and `PayoutSettled`, and the notification module subscribes to them. Handlers run inside the producer's DB transaction, so an alert is committed together with the money movement (an outbox). A worker then delivers SMS and push with `SKIP LOCKED`.

### Money correctness
- **Double-entry ledger.** Every movement is a transaction with balanced entries (the sum is always 0). Amounts are integer kobo, never floats.
- **Accounts:** pensioner wallets, PFA pool, payout clearing, external settlement, external funding.
- **Database-enforced invariants:** `CHECK (balance >= 0)` on accounts; `UNIQUE (pfa_id, period)` on runs and `UNIQUE (pensioner_id, period)` on items, so nobody is paid twice in a month; a maker ≠ checker `CHECK`; unique idempotency keys and provider references.
- **Concurrency:** rows are locked with `SELECT … FOR NO KEY UPDATE` in sorted id order. This avoids deadlocks and doesn't block foreign-key checks. The concurrency test caught a real deadlock under plain `FOR UPDATE`.
- **Append-only:** `audit_logs` and `ledger_entries` reject UPDATE and DELETE through a Postgres trigger. `GET /admin/audit/verify` recomputes the hash chain.
- **Withdrawals:** money moves wallet → clearing, then the provider is called. Success moves clearing → settlement. A definite failure creates a reversal back to the wallet. An *unknown* outcome stays PENDING until the webhook or reconciliation resolves it. Money is never refunded on a guess.
- **Anti-ghost rules:** a pensioner is paid only if they are active, registered, KYC-verified, have passed liveness within 12 months, and have an active wallet. These rules are checked when the run is prepared and again at pay time. Ineligible pensioners appear on the exception report with a reason.
- **Ownership:** a payout account must resolve (bank name enquiry) to the pensioner's own first name and surname.

### Security (NFR Table 3.2)
- Passwords and PINs use bcrypt with work factor 12.
- NIN, BVN and account numbers use AES-256-GCM at rest, plus an HMAC blind index so they can still be looked up and kept unique.
- 15-minute JWT access tokens. Refresh tokens are opaque, rotated on every use, and reuse of an old one revokes the whole token family.
- Login lockout, PIN lockout, and per-route rate limits (Redis, with in-memory fallback).
- Security headers and a request ID on every response. Sensitive values are masked in API responses and audit logs.
- In production the API refuses to start with default secrets.

### Requirements traceability (Table 3.1)
| FR | Where |
|---|---|
| 1–2 Register with NIN/BVN, verify against NIMC/NIBSS | `POST /auth/register`, `providers/identity.py` |
| 3 Remote biometric liveness | `POST /identity/liveness/challenge` and `/verify`; `Liveness.tsx` (camera) |
| 4 Link a mobile-money or bank wallet | `/wallet/linked-accounts` (Paystack name enquiry and transfer recipient) |
| 5 Automatic monthly disbursement | `DisbursementService.run_scheduled` (worker) and manual runs |
| 6 SMS and push alerts | Notification module and outbox dispatcher; Expo push |
| 7 History and status (app and USSD) | `/wallet/transactions` (keyset pagination), `POST /ussd` |
| 8 Admin dashboard, exceptions, flagged accounts | `/admin/dashboard`, `/admin/flagged`, `/runs/{id}/items` |
| 9 RBAC across four roles | `core/rbac.py` (role → permission map, PFA scoping) |
| 10 Two-level maker-checker for overrides | `/admin/disbursements/overrides` (PFA checker, then PenCom) |

### Payment provider
Set `PAYMENT_PROVIDER=paystack` and `PAYSTACK_SECRET_KEY`, then register `https://<host>/api/v1/webhooks/payments` in the Paystack dashboard. The integration uses Paystack Transfers: bank list, account resolve, transfer recipient, transfer, verify, and HMAC-SHA512 webhook signatures. OPay, PalmPay, Moniepoint and Paga are supported as NUBAN mobile-money wallets. NIMC/NIBSS and liveness scoring sit behind interfaces (`providers/identity.py`); a licensed verifier such as Smile ID, Prembly or VerifyMe plugs in there.

### Production notes
- Run the API with `RUN_BACKGROUND_JOBS=false` on API replicas and one `python -m app.cli worker` (as in the compose file).
- Terminate TLS 1.3 at the load balancer or ingress.
- Swap `ConsoleSms` for a real SMS gateway such as Termii or Africa's Talking, and set `PUSH_ENABLED=true`.
