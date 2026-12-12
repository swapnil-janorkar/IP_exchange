"""Audit log query endpoints for admins and deal participants."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.core.audit_models import AuditLog
from app.core.database import get_db
from app.deals.service import has_completed_nda
from app.patents.exchange_models import Deal, Document, DocumentRequest, DocumentType, ESignRequest
from app.verification.dependencies import require_admin

router = APIRouter(tags=["audit"])


class AuditLogOut(BaseModel):
    id: int
    actor_id: int | None
    actor_email: str | None = None
    actor_role: str | None = None
    resource_type: str
    resource_id: int | None
    action: str
    outcome: str
    detail: str | None
    ip_address: str | None
    created_at: datetime


async def serialize_audit_logs(
    logs: list[AuditLog],
    db: AsyncSession,
) -> list[dict]:
    """Attach actor email/role to audit log rows in a single batch query."""
    actor_ids = {entry.actor_id for entry in logs if entry.actor_id is not None}
    users_by_id: dict[int, User] = {}
    if actor_ids:
        user_res = await db.execute(select(User).where(User.id.in_(actor_ids)))
        users_by_id = {u.id: u for u in user_res.scalars().all()}

    serialized: list[dict] = []
    for entry in logs:
        actor = users_by_id.get(entry.actor_id) if entry.actor_id is not None else None
        serialized.append(
            {
                "id": entry.id,
                "actor_id": entry.actor_id,
                "actor_email": actor.email if actor else None,
                "actor_role": actor.role.value if actor else None,
                "resource_type": entry.resource_type,
                "resource_id": entry.resource_id,
                "action": entry.action,
                "outcome": entry.outcome,
                "detail": entry.detail,
                "ip_address": entry.ip_address,
                "created_at": entry.created_at,
            }
        )
    return serialized


async def get_deal_audit_logs(
    deal: Deal,
    db: AsyncSession,
    *,
    is_admin: bool = False,
) -> list[dict]:
    """Return chronological audit log entries scoped to a deal and its child resources."""
    nda_done = await has_completed_nda(db, deal)

    doc_query = select(Document.id).where(Document.deal_id == deal.id)
    if is_admin or nda_done:
        doc_query = select(Document.id).where(
            or_(Document.deal_id == deal.id, Document.patent_id == deal.patent_id)
        )
    else:
        doc_query = select(Document.id).where(
            Document.deal_id == deal.id,
            Document.doc_type == DocumentType.NDA,
        )

    doc_ids = list((await db.execute(doc_query)).scalars().all())
    doc_req_ids = list(
        (await db.execute(select(DocumentRequest.id).where(DocumentRequest.deal_id == deal.id)))
        .scalars()
        .all()
    )
    esign_ids = list(
        (await db.execute(select(ESignRequest.id).where(ESignRequest.deal_id == deal.id)))
        .scalars()
        .all()
    )

    filters = [
        and_(AuditLog.resource_type == "deal", AuditLog.resource_id == deal.id),
        and_(
            AuditLog.resource_type == "patent",
            AuditLog.resource_id == deal.patent_id,
            AuditLog.action.in_(["mark_sold", "list", "approve"]) if not is_admin else True,
        ),
    ]
    if doc_ids:
        filters.append(and_(AuditLog.resource_type == "document", AuditLog.resource_id.in_(doc_ids)))
    if doc_req_ids:
        filters.append(
            and_(
                AuditLog.resource_type == "document_request",
                AuditLog.resource_id.in_(doc_req_ids),
            )
        )
    if esign_ids:
        filters.append(
            and_(AuditLog.resource_type == "esign_request", AuditLog.resource_id.in_(esign_ids))
        )

    result = await db.execute(
        select(AuditLog)
        .where(or_(*filters))
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    )
    return await serialize_audit_logs(list(result.scalars().all()), db)


@router.get("/admin/audit-logs", response_model=list[AuditLogOut])
async def list_platform_audit_logs(
    resource_type: str | None = Query(default=None, max_length=100),
    resource_id: int | None = Query(default=None, ge=1),
    action: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Admin-only view of the append-only platform audit trail."""
    query = select(AuditLog)
    if resource_type:
        query = query.where(AuditLog.resource_type == resource_type)
    if resource_id is not None:
        query = query.where(AuditLog.resource_id == resource_id)
    if action:
        query = query.where(AuditLog.action == action)

    query = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    result = await db.execute(query)
    return await serialize_audit_logs(list(result.scalars().all()), db)
