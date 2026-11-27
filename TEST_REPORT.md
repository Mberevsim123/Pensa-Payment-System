# Pensa verification — 15 November 2026

## Environment

- Project Python environment: `.venv/` (Python 3.12).
- Backend dependencies installed and captured in `backend/requirements-dev.lock.txt`.
  `pip check` reported no broken requirements. Prebuilt packages were preferred
  because the latest cryptography source build attempted to install Rust and ran
  out of disk space on this Mac.
- Existing mobile dependencies verified; Expo ESLint dependencies installed.
- Isolated PostgreSQL 16 cluster: `/private/tmp/pensa-test-postgres`, port `55432`.
  Integration tests use `pensionpay_test`; the seeded demo uses `pensionpay`.
- Local secrets generated in ignored `backend/.env`; phone URL configured in
  ignored `mobile/.env`.

## Results

| Check | Result |
| --- | --- |
| Backend integration suite against PostgreSQL | 26 passed in 40.91 seconds |
| Live pensioner API: login, profile, wallet, history, linked accounts, notifications | Passed |
| Live admin API: login, dashboard, pensioners, runs, audit verification | Passed |
| Browser CORS | Passed |
| TypeScript | Passed |
| Expo ESLint | Passed, no warnings |
| Build endpoint policy tests | 4 passed |
| Expo Doctor | 20/20 checks passed |
| Release JavaScript export | Android + iOS Hermes bundles and web bundle exported to `mobile/dist/` |
| Native config introspection | Local Android permits HTTP; public Android blocks HTTP; local iOS network exception absent from public config |
| Custom icon assets | App, Android adaptive and splash: 1024 × 1024; web favicon: 48 × 48 |
| Chrome, 390 × 844 viewport | Welcome, sign-in, pensioner balance, history navigation and registration form checked |

The browser signed in as the seeded pensioner and displayed ₦85,000.00. The
registration identity/date-of-birth form rendered. Registration was not submitted
against the seeded demo; registration behavior is covered by backend tests.

## Running locally

The demo API was started at `http://10.254.232.75:8000`, with API documentation at
`http://10.254.232.75:8000/docs`. The exported web frontend was served at
`http://127.0.0.1:8080`. These addresses are temporary and depend on the Mac remaining
on this network. Another existing application occupies loopback port 8000; use
the LAN address for Pensa on this machine.

If the local PostgreSQL server has stopped:

```sh
pg_ctl -D /private/tmp/pensa-test-postgres \
  -l /private/tmp/pensa-test-postgres.log \
  -o '-p 55432 -k /private/tmp -h 127.0.0.1' start
```

Start the API from `backend/` with:

```sh
DEBUG=false ../.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Distribution

Expo project: [@aondofa/pensa-pension-wallet](https://expo.dev/accounts/aondofa/projects/pensa-pension-wallet).
The user approved uploading the mobile source to Expo for the signed APK build.
The Android release build completed successfully on 15 November 2026 at 16:22 WAT:
[Expo build](https://expo.dev/accounts/aondofa/projects/pensa-pension-wallet/builds/305a9d04-b5c3-4167-aa76-427941e9d1a1).
[Download the APK](https://expo.dev/artifacts/eas/skToLyDX8Abrj_mX_urTMUAHmjLKOnzgUnWundjdhXk.apk).
The local copy is `mobile/artifacts/Pensa-1.0.0-local.apk` (106,353,864 bytes, about 101 MiB). ZIP integrity, package ID, APK signing-block presence and the embedded LAN endpoint were checked. It contains arm64-v8a, armeabi-v7a, x86 and x86_64 native libraries. SHA-256 is saved beside the APK; this does not replace device installation or cryptographic signature verification.

The local APK embeds `http://10.254.232.75:8000`; it requires the phone and this Mac
to share a reachable Wi-Fi network. It does not include the backend or database.

[Build and installation instructions](mobile/BUILDING.md) cover WhatsApp sharing,
public HTTPS builds, signing continuity and separate iPhone distribution. No
public backend was deployed or public API hostname supplied. Public builds are
prepared but require that actual endpoint in the Expo preview/production environment.

Physical Android/iOS installation, camera, biometrics and remote push still need
device testing. Exporting an iOS bundle does not produce an installable iPhone app.
