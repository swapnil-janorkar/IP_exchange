"""Enqueue inbox and email together with the business transaction."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User, UserRole
from app.core.config import settings
from app.notifications.models import Notification
from app.patents.exchange_models import Deal
from app.patents.models import Patent


# Plain text shared by both channels. Keep private details behind authentication.
TEMPLATES = {
    "pending_verification": "Patent #{id} is ready for verification.",
    "additional_info_requested": "More information is needed for patent #{id}. Review the feedback and resubmit.",
    "verified": "Patent #{id} is verified and awaiting publication.",
    "rejected": "Patent #{id} was rejected. Review the feedback in your portfolio.",
    "listed": "Patent #{id} is now listed in the marketplace.",
    "sold": "Patent #{id} has been marked sold.",
    "interest": "An organisation expressed interest in your patent. Review deal #{id}.",
    "nda_uploaded": "The NDA for deal #{id} is ready to sign.",
    "nda_signed": "The other party signed the NDA for deal #{id}.",
    "nda_complete": "Both parties signed the NDA for deal #{id}. Document sharing is open.",
    "document_shared": "A document was shared in deal #{id}.",
    "document_requested": "The buyer requested a document for deal #{id}.",
    "document_approved": "Your document request for deal #{id} was approved.",
    "document_declined": "Your document request for deal #{id} was declined.",
    "esign_requested": "An agreement for deal #{id} is ready for your signature.",
    "esign_signed": "One party signed an agreement for deal #{id}.",
    "esign_rejected": "A party declined to sign an agreement for deal #{id}.",
    "esign_cancelled": "An agreement signing request for deal #{id} was cancelled.",
    "deal_signed": "Both parties signed an agreement for deal #{id}. Admin closure is pending.",
    "deal_completed": "Deal #{id} is complete and the patent has been sold.",
    "deal_cancelled": "Deal #{id} was cancelled.",
}


async def _admins(db: AsyncSession) -> set[int]:
    return set(await db.scalars(select(User.id).where(User.role == UserRole.ADMIN, User.is_active)))


def _enqueue(db: AsyncSession, recipients: set[int], event: str, resource_id: int, path: str):
    for recipient in recipients:
        db.add(Notification(
            recipient_id=recipient,
            event=event,
            message=TEMPLATES[event].format(id=resource_id),
            path=path,
            email_due_at=datetime.now(timezone.utc) if settings.smtp_host else None,
        ))


async def notify_patent(db: AsyncSession, patent: Patent):
    review = patent.status.value == "pending_verification"
    recipients = await _admins(db) if review else {patent.owner_id}
    _enqueue(db, recipients, patent.status.value, patent.id, "/admin" if review else "/patents")


async def notify_deal(db: AsyncSession, deal: Deal, event: str, actor_id: int):
    recipients = {deal.buyer_id, deal.seller_id} - {actor_id}
    if event in {"document_approved", "document_declined"}:
        recipients = {deal.buyer_id}
    if event in {"esign_signed", "esign_rejected", "deal_signed", "nda_complete"}:
        _enqueue(db, await _admins(db), event, deal.id, "/admin?tab=deals")
    _enqueue(db, recipients, event, deal.id, f"/deals/{deal.id}")
