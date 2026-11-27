# Pensa requirements and release status

This file maps the supplied project report (Tables 3.1 and 3.2 and Chapter 4)
to the implementation in this checkout. It is not a claim of certification or
proof that the report's historical test figures have been reproduced.

| Requirement | Current implementation and remaining work |
| --- | --- |
| FR1 account creation | Phone/password registration is available, as explicitly requested by the owner. The legacy API also supports NIN/BVN enrollment matching. The mobile flow does not provide legacy matching, and a phone-only account is not linked to a pension record. A secure record-claiming process is still needed. |
| FR2 identity verification | Consented Dojah NIN/BVN verification is implemented for an already-linked pensioner; provider credentials and entitlement are required. BVN validate may require manual review. It does not verify identity before phone-only account creation, by the owner's instruction. |
| FR3 proof of life | Challenge and camera flows exist, but server scoring is a simulator and does not verify a live face, challenge actions or an enrollment image. A real, independently evaluated provider and privacy/consent handling are required. |
| FR4 wallet linking | Bank/account name resolution and Paystack recipient linking exist; provider and actual bank coverage need live integration testing. |
| FR5 scheduled pension payment | Scheduler posts eligible pension credits to internal wallets; automatic payout is opt-in and uses single Paystack transfers. This differs from the report's direct bulk-transfer architecture. External pool funding is not verified, so manual funding is disabled in production. |
| FR6 notifications | In-app outbox and Expo push are implemented. Africa's Talking SMS is available when credentials are configured; console mode remains the default. Provider acceptance, push receipts, retries and device behavior require live validation. |
| FR7 history and USSD | Mobile history, receipts and USSD balance, last payment, statement, schedule and proof-of-life status are implemented. USSD withdrawals are not implemented; an external gateway and shortcode are required. |
| FR8 administrator dashboard | Monitoring, exception lists and flagged accounts exist; validate with production-scale data and authorized staff. |
| FR9 access control | Four roles and server-side permissions exist. Security testing and operational identity administration remain required. |
| FR10 manual overrides | Two-level maker-checker workflow and audit exist; deployment must provide independent authorized users. |
| Transport and stored data | Sensitive fields use AES-GCM; bcrypt is configured. TLS 1.3 termination, secret management, backup and recovery are deployment responsibilities and have not been verified here. |
| Performance and availability | Report targets (8,000 payments/min, <=2 s, >=99.5% uptime and <=60 s failover) are not established by the current test suite. Production-like load testing, monitoring and failover exercises are required. |
| Scalability | Current backend is a modular application, not the independently deployable services and Celery topology described in Chapter 4. Horizontal scaling and shared worker behavior require design and load verification. |
| Accessibility and compliance | WCAG 2.1 AA conformance, Nigerian data-protection and payments obligations, regulatory approval and operational controls have not been audited or certified. |

The owner's later request for deposits and user-to-user transfers extends the
report's pension-disbursement scope. Internal wallet-to-wallet transfers are
implemented for active, identity-verified pensioners with funded linked wallets;
they need device, provider, security and operational testing. Paystack checkout
and server-verified deposit crediting are implemented for linked, verified
pensioners, but live provider, settlement, chargeback and device testing remain.
Phone-only accounts still do not have wallets.
Production startup remains blocked while real liveness and verified external
funding are absent. Test keys, simulated identity, console SMS and synthetic
ledger balances must not be represented as real-money readiness.
