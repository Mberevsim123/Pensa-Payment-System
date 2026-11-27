"""Keyset (cursor) pagination helpers: stable under concurrent inserts and O(log n)
per page thanks to composite (created_at, id) indexes — no OFFSET scans."""
from __future__ import annotations

import base64
import uuid
from datetime import datetime

from app.core.errors import DomainError


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{row_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        ts, rid = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(ts), uuid.UUID(rid)
    except Exception:
        raise DomainError("Invalid cursor", code="invalid_cursor")
