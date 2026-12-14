from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.core.database import get_db
from app.notifications.models import Notification

router = APIRouter(prefix="/notifications", tags=["notifications"])


class InboxItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    event: str
    message: str
    path: str
    created_at: datetime
    read_at: datetime | None


class Inbox(BaseModel):
    unread: int
    items: list[InboxItem]


@router.get("", response_model=Inbox)
async def inbox(
    limit: int = Query(30, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mine = Notification.recipient_id == user.id
    items = await db.scalars(select(Notification).where(mine).order_by(Notification.id.desc()).limit(limit))
    unread = await db.scalar(select(func.count(Notification.id)).where(mine, Notification.read_at.is_(None)))
    return {"items": list(items), "unread": unread}


@router.patch("/read-all", status_code=204)
async def read_all(
    through: int = Query(ge=1),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(update(Notification).where(
        Notification.recipient_id == user.id,
        Notification.id <= through,
        Notification.read_at.is_(None),
    ).values(read_at=datetime.now(timezone.utc)))
    await db.commit()


@router.patch("/{item_id}/read", status_code=204)
async def read_one(
    item_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    item = await db.scalar(select(Notification).where(
        Notification.id == item_id, Notification.recipient_id == user.id
    ))
    if not item:
        raise HTTPException(404, "Notification not found")
    if not item.read_at:
        item.read_at = datetime.now(timezone.utc)
        await db.commit()
