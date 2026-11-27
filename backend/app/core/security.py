"""Password hashing, JWT access tokens, opaque refresh tokens, field encryption."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- passwords / PINs
def hash_secret(raw: str) -> str:
    return bcrypt.hashpw(raw.encode(), bcrypt.gensalt(rounds=settings.bcrypt_rounds)).decode()


def verify_secret(raw: str, hashed: str | None) -> bool:
    if not hashed:
        # Burn comparable time to avoid user-enumeration timing differences.
        bcrypt.checkpw(b"x", _DUMMY_HASH)
        return False
    return bcrypt.checkpw(raw.encode(), hashed.encode())


_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt(rounds=4))


# ---------------------------------------------------------------- tokens
def create_access_token(*, user_id: uuid.UUID, role: str, pfa_id: uuid.UUID | None, session_id: uuid.UUID) -> str:
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "role": role,
        "pfa": str(pfa_id) if pfa_id else None,
        "sid": str(session_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---------------------------------------------------------------- field encryption (AES-256-GCM)
_aes = AESGCM(base64.b64decode(settings.data_encryption_key))
_bidx_key = base64.b64decode(settings.blind_index_key)


def encrypt_field(plaintext: str) -> str:
    nonce = os.urandom(12)
    ct = _aes.encrypt(nonce, plaintext.encode(), None)
    return base64.b64encode(nonce + ct).decode()


def decrypt_field(token: str) -> str:
    raw = base64.b64decode(token)
    return _aes.decrypt(raw[:12], raw[12:], None).decode()


def blind_index(value: str, *, namespace: str) -> str:
    """Deterministic keyed hash so encrypted fields remain searchable/unique."""
    msg = f"{namespace}:{value.strip()}".encode()
    return hmac.new(_bidx_key, msg, hashlib.sha256).hexdigest()


def mask(value: str, visible: int = 4) -> str:
    return "*" * max(len(value) - visible, 0) + value[-visible:]


def new_reference(prefix: str) -> str:
    # Paystack-compatible: lowercase alphanumerics + "_" , 16–50 chars
    return f"{prefix}_{uuid.uuid4().hex}"
