from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.core.deps import DB, CurrentUser
from app.modules.notifications.service import NotificationService

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = {"from_attributes": True}
    id: uuid.UUID
    event: str
    title: str
    body: str
    data: dict
    read_at: datetime | None
    created_at: datetime


class InboxOut(BaseModel):
    items: list[NotificationOut]
    next_cursor: str | None
    unread: int


class MarkReadIn(BaseModel):
    ids: list[uuid.UUID] | None = Field(None, description="Omit to mark everything read")


class PushTokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=255)
    platform: str = Field(pattern="^(android|ios|web)$")


@router.get("", response_model=InboxOut)
async def inbox(user: CurrentUser, db: DB, limit: int = Query(20, ge=1, le=100), cursor: str | None = None):
    items, nxt, unread = await NotificationService(db).inbox(user.user_id, limit=limit, cursor=cursor)
    return InboxOut(items=items, next_cursor=nxt, unread=unread)


@router.post("/read")
async def mark_read(data: MarkReadIn, user: CurrentUser, db: DB):
    return {"updated": await NotificationService(db).mark_read(user.user_id, data.ids)}


@router.post("/push-tokens", status_code=204)
async def register_push_token(data: PushTokenIn, user: CurrentUser, db: DB):
    await NotificationService(db).register_push_token(user.user_id, data.token, data.platform)
