"""Audit log and user activity feed endpoints (JSON + CSV export)."""

from __future__ import annotations

import csv
from datetime import datetime
import io

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.core.audit_models import AuditLog
from app.core.database import get_db
from app.deals.service import has_completed_nda
from app.patents.exchange_models import Deal, Document, DocumentRequest, DocumentType, ESignRequest
from app.patents.models import Patent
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


def _apply_common_filters(
    query,
    *,
    resource_type: str | None = None,
    resource_id: int | None = None,
    action: str | None = None,
    outcome: str | None = None,
    actor_id: int | None = None,
    q: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
):
    if resource_type:
        query = query.where(AuditLog.resource_type == resource_type)
    if resource_id is not None:
        query = query.where(AuditLog.resource_id == resource_id)
    if action:
        query = query.where(AuditLog.action == action)
    if outcome:
        query = query.where(AuditLog.outcome == outcome)
    if actor_id is not None:
        query = query.where(AuditLog.actor_id == actor_id)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.where(or_(AuditLog.detail.ilike(term), AuditLog.action.ilike(term)))
    if since is not None:
        query = query.where(AuditLog.created_at >= since)
    if until is not None:
        query = query.where(AuditLog.created_at <= until)
    return query


@router.get("/activity/mine", response_model=list[AuditLogOut])
async def list_my_activity(
    resource_type: str | None = Query(default=None, max_length=100),
    action: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """
    Cross-cutting activity log for the current user across actions they triggered
    as well as events affecting patents they own or deals they participate in.
    """
    scope_filters = [AuditLog.actor_id == user.id]

    if user.role != UserRole.ADMIN:
        own_patent_ids = list(
            (await db.execute(select(Patent.id).where(Patent.owner_id == user.id)))
            .scalars()
            .all()
        )
        my_deal_ids = list(
            (
                await db.execute(
                    select(Deal.id).where(
                        or_(Deal.seller_id == user.id, Deal.buyer_id == user.id)
                    )
                )
            )
            .scalars()
            .all()
        )
        if own_patent_ids:
            scope_filters.append(
                and_(AuditLog.resource_type == "patent", AuditLog.resource_id.in_(own_patent_ids))
            )
        if my_deal_ids:
            scope_filters.append(
                and_(AuditLog.resource_type == "deal", AuditLog.resource_id.in_(my_deal_ids))
            )
    else:
        # Admin can view full activity from /admin/audit-logs, or own events here;
        # including system/security events gives admins full visibility in /activity/mine too.
        scope_filters.append(AuditLog.resource_type == "security")

    query = select(AuditLog).where(or_(*scope_filters))
    query = _apply_common_filters(
        query,
        resource_type=resource_type,
        action=action,
        outcome=outcome,
        q=q,
    )
    query = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    result = await db.execute(query)
    return await serialize_audit_logs(list(result.scalars().all()), db)


@router.get("/admin/audit-logs", response_model=list[AuditLogOut])
async def list_platform_audit_logs(
    resource_type: str | None = Query(default=None, max_length=100),
    resource_id: int | None = Query(default=None, ge=1),
    action: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, max_length=20),
    actor_id: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=120),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Admin-only filterable view of the append-only platform audit trail."""
    query = _apply_common_filters(
        select(AuditLog),
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        outcome=outcome,
        actor_id=actor_id,
        q=q,
        since=since,
        until=until,
    )
    query = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    result = await db.execute(query)
    return await serialize_audit_logs(list(result.scalars().all()), db)


@router.get("/admin/audit-logs/export")
async def export_platform_audit_logs(
    resource_type: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=500, ge=1, le=2000),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Export filtered platform audit trail as CSV."""
    query = _apply_common_filters(
        select(AuditLog),
        resource_type=resource_type,
        outcome=outcome,
        q=q,
    )
    query = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    rows = await serialize_audit_logs(list((await db.execute(query)).scalars().all()), db)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["id", "created_at", "actor_email", "actor_role", "resource_type", "resource_id", "action", "outcome", "ip_address", "detail"]
    )
    for row in rows:
        writer.writerow([
            row["id"],
            row["created_at"].isoformat() if row["created_at"] else "",
            row["actor_email"] or "",
            row["actor_role"] or "",
            row["resource_type"],
            row["resource_id"] if row["resource_id"] is not None else "",
            row["action"],
            row["outcome"],
            row["ip_address"] or "",
            row["detail"] or "",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ipx_audit_logs.csv"'},
    )
