"""
Admin verification workflow.

Status flow this module owns:
    PENDING_VERIFICATION --approve-----------> VERIFIED --list--> LISTED
    PENDING_VERIFICATION --reject----------->  REJECTED  (owner can edit + resubmit)
    PENDING_VERIFICATION --request-info-----> ADDITIONAL_INFO_REQUESTED
    LISTED               --mark-sold--------> SOLD

Patents track owns the model and the owner-facing transitions (submit,
edit); this module only ever moves a patent *forward* from
PENDING_VERIFICATION, and only for admins.
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.core.audit_service import record_audit_log
from app.core.database import get_db
from app.notifications.service import notify_patent
from app.patents.models import Patent, PatentStatus
from app.patents.schemas import PatentOut
from app.search.vector_index import vector_index
from app.verification.dependencies import require_admin
from app.verification.schemas import RejectRequest, RequestInfoRequest

logger = logging.getLogger(__name__)

router = APIRouter()


async def _get_patent_or_404(patent_id: int, db: AsyncSession) -> Patent:
    patent = await db.get(Patent, patent_id)
    if patent is None or patent.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patent not found")
    return patent


def _require_status(patent: Patent, expected: PatentStatus) -> None:
    if patent.status != expected:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Expected status '{expected.value}', patent is '{patent.status.value}'",
        )


@router.get("/queue", response_model=list[PatentOut])
async def verification_queue(
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[Patent]:
    """Patents awaiting admin action, oldest first — a FIFO queue for admins.

    Includes PENDING_VERIFICATION, ADDITIONAL_INFO_REQUESTED (owner may have
    responded), and VERIFIED (pending listing decision).
    """
    result = await db.execute(
        select(Patent)
        .where(
            Patent.deleted_at.is_(None),
            Patent.status.in_([
                PatentStatus.PENDING_VERIFICATION,
                PatentStatus.ADDITIONAL_INFO_REQUESTED,
                PatentStatus.VERIFIED,
                PatentStatus.LISTED,
            ])
        )
        .order_by(Patent.created_at.asc(), Patent.id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


_APPROVABLE_STATUSES = {
    PatentStatus.PENDING_VERIFICATION,
    PatentStatus.ADDITIONAL_INFO_REQUESTED,
}

_REJECTABLE_STATUSES = {
    PatentStatus.PENDING_VERIFICATION,
    PatentStatus.ADDITIONAL_INFO_REQUESTED,
}


def _require_one_of(patent: Patent, allowed: set) -> None:
    if patent.status not in allowed:
        status_list = ", ".join(f"'{s.value}'" for s in allowed)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Patent is in '{patent.status.value}' status. Expected one of: {status_list}",
        )


@router.post("/{patent_id}/approve", response_model=PatentOut)
async def approve_patent(
    patent_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    patent = await _get_patent_or_404(patent_id, db)
    _require_one_of(patent, _APPROVABLE_STATUSES)

    patent.status = PatentStatus.VERIFIED
    patent.rejection_reason = None

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="approve",
        detail=f"Admin approved patent #{patent.id} ('{patent.title}') -> VERIFIED.",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)

    # Trigger AI summary + embedding generation in the background (non-blocking)
    background_tasks.add_task(_run_ai_pipeline, patent.id)

    return patent


@router.post("/{patent_id}/reject", response_model=PatentOut)
async def reject_patent(
    patent_id: int,
    body: RejectRequest,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    patent = await _get_patent_or_404(patent_id, db)
    _require_one_of(patent, _REJECTABLE_STATUSES)

    patent.status = PatentStatus.REJECTED
    patent.rejection_reason = body.reason

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="reject",
        detail=f"Admin rejected patent #{patent.id}. Reason: {body.reason}",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)
    return patent


@router.post("/{patent_id}/request-info", response_model=PatentOut)
async def request_info(
    patent_id: int,
    body: RequestInfoRequest,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """PENDING_VERIFICATION -> ADDITIONAL_INFO_REQUESTED.

    Admin asks the innovator to provide more information before the patent can
    be approved. The message is stored in ``rejection_reason`` (reusing the
    existing nullable field) so the owner can read it.
    """
    patent = await _get_patent_or_404(patent_id, db)
    _require_status(patent, PatentStatus.PENDING_VERIFICATION)

    patent.status = PatentStatus.ADDITIONAL_INFO_REQUESTED
    patent.rejection_reason = body.message  # reuse existing field for the info request message

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="request_info",
        detail=f"Admin requested additional info for patent #{patent.id}: {body.message}",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)
    return patent


@router.post("/{patent_id}/mark-sold", response_model=PatentOut)
async def mark_sold(
    patent_id: int,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """LISTED -> SOLD. Closes the deal — patent is removed from public search."""
    patent = await _get_patent_or_404(patent_id, db)
    _require_status(patent, PatentStatus.LISTED)

    patent.status = PatentStatus.SOLD

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="mark_sold",
        detail=f"Admin manually marked patent #{patent.id} as SOLD and removed it from search.",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)
    vector_index.remove_patent(patent.id)
    return patent


@router.post("/{patent_id}/list", response_model=PatentOut)
async def list_patent(
    patent_id: int,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """VERIFIED -> LISTED. A separate step from approval, so admins can
    verify authenticity first and decide when to actually publish."""
    patent = await _get_patent_or_404(patent_id, db)
    _require_status(patent, PatentStatus.VERIFIED)

    patent.status = PatentStatus.LISTED

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="list",
        detail=f"Admin published patent #{patent.id} ('{patent.title}') to marketplace -> LISTED.",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)
    vector_index.invalidate()
    return patent


# ---------------------------------------------------------------------------
# Regenerate AI summary on demand
# ---------------------------------------------------------------------------


@router.post("/{patent_id}/regenerate-summary", response_model=PatentOut)
async def regenerate_summary(
    patent_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """
    Force-regenerate the AI summary (and embedding) for a patent.

    Useful after:
    - Adding / restoring an OpenAI API key
    - Updating a patent's description after approval
    - The original background task failed silently

    Works on VERIFIED or LISTED patents.
    """
    patent = await _get_patent_or_404(patent_id, db)
    if patent.status not in {PatentStatus.VERIFIED, PatentStatus.LISTED}:
        from fastapi import HTTPException
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Patent must be VERIFIED or LISTED to regenerate summary (is '{patent.status.value}')",
        )

    # Clear existing summary so caller can see it's being regenerated
    patent.ai_summary = None
    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="regenerate_summary",
        detail=f"Admin triggered AI summary regeneration for patent #{patent.id}.",
        request=request,
    )
    await db.commit()
    await db.refresh(patent)

    background_tasks.add_task(_run_ai_pipeline, patent.id)
    return patent


# ---------------------------------------------------------------------------
# Background AI pipeline
# ---------------------------------------------------------------------------


async def _run_ai_pipeline(patent_id: int) -> None:
    """Run AI summary + embedding in a fresh DB session (background task)."""
    from app.core.database import AsyncSessionLocal
    from app.ai.service import generate_patent_summary, generate_and_store_embedding

    try:
        async with AsyncSessionLocal() as session:
            from app.patents.models import Patent
            patent = await session.get(Patent, patent_id)
            if patent is None:
                return
            await generate_patent_summary(patent, session)
            await generate_and_store_embedding(patent, session)
    except Exception as exc:
        logger.error("AI pipeline failed for patent #%d: %s", patent_id, exc)
