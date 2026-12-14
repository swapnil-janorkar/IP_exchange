"""SMTP delivery with a database lease so API workers can safely share the queue."""

import asyncio
import logging
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.notifications.models import Notification

logger = logging.getLogger(__name__)


def send_email(recipient: str, message: str) -> None:
    mail = EmailMessage()
    mail["From"] = settings.smtp_from
    mail["To"] = recipient
    mail["Subject"] = f"IP Exchange | {message.split('.')[0]}"
    mail.set_content(f"{message}\n\nSign in to review this update at {settings.frontend_url.rstrip('/')}/\n")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        if settings.smtp_starttls:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password or "")
        smtp.send_message(mail)


async def deliver_next(db: AsyncSession) -> bool:
    now = datetime.now(timezone.utc)
    due = Notification.email_due_at <= now
    candidate = (
        select(Notification.id).where(due)
        .order_by(Notification.email_due_at, Notification.id).limit(1).scalar_subquery()
    )
    lease = now + timedelta(minutes=5)
    item = await db.scalar(
        update(Notification).where(Notification.id == candidate, due)
        .values(email_due_at=lease, email_attempts=Notification.email_attempts + 1)
        .returning(Notification).execution_options(synchronize_session=False, populate_existing=True)
    )
    if not item:
        return False
    recipient = await db.scalar(select(User.email).where(User.id == item.recipient_id, User.is_active))
    await db.commit()  # release the row lock before SMTP
    retry, sent = None, None
    if recipient:
        try:
            await asyncio.to_thread(send_email, recipient, item.message)
            sent = datetime.now(timezone.utc)
        except Exception:
            logger.warning("Notification %s failed email attempt %s", item.id, item.email_attempts)
            if item.email_attempts < 5:
                retry = datetime.now(timezone.utc) + timedelta(minutes=2 ** (item.email_attempts - 1))

    await db.execute(
        update(Notification).where(Notification.id == item.id, Notification.email_due_at == lease)
        .values(email_due_at=retry, email_sent_at=sent).execution_options(synchronize_session=False)
    )
    await db.commit()
    return True


async def run_outbox():
    while True:
        try:
            async with AsyncSessionLocal() as db:
                if await deliver_next(db):
                    continue
        except Exception:
            logger.exception("Unable to process email queue")
        await asyncio.sleep(5)
