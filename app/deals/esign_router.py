"""
Admin-overseen e-sign flow & deal completion router.

Admin endpoints:
  GET    /admin/deals                                   -> list all deals for oversight
  POST   /admin/deals/{deal_id}/esign-requests          -> create e-sign request (PENDING_ADMIN)
  GET    /admin/deals/{deal_id}/esign-requests          -> list e-sign requests for deal
  GET    /admin/esign-requests/{esign_id}               -> get single e-sign request
  POST   /admin/esign-requests/{esign_id}/initiate      -> initiate e-sign (PENDING_PARTIES)
  POST   /admin/esign-requests/{esign_id}/cancel        -> cancel e-sign request
  POST   /admin/deals/{deal_id}/complete                -> complete signed deal & mark patent SOLD

Party endpoints:
  GET    /esign-requests/{esign_id}                     -> view e-sign request
  POST   /esign-requests/{esign_id}/sign                -> party signs document
  POST   /esign-requests/{esign_id}/reject              -> party declines signing
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.core.audit_service import record_audit_log
from app.core.database import get_db
from app.deals.service import get_nda_document, get_nda_signer_ids, has_completed_nda, resolve_document_path
from app.patents.exchange_models import (
    Deal,
    DealStatus,
    DocRequestStatus,
    Document,
    DocumentRequest,
    DocumentType,
    ESignRequest,
    ESignStatus,
    Signature,
    SignatureStatus,
)
from app.patents.exchange_schemas import (
    AdminDealSummaryOut,
    DealCompleteRequest,
    DealSummaryOut,
    ESignInitiate,
    ESignReject,
    ESignRequestCreate,
    ESignRequestOut,
)
from app.patents.models import Patent, PatentStatus
from app.verification.dependencies import require_admin

admin_router = APIRouter(prefix="/admin", tags=["admin-esign"])
party_router = APIRouter(prefix="/esign-requests", tags=["esign"])


async def _get_esign_or_404(esign_id: int, db: AsyncSession) -> ESignRequest:
    esign = await db.get(ESignRequest, esign_id)
    if esign is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "E-sign request not found.")
    return esign


async def build_esign_out(esign: ESignRequest, db: AsyncSession) -> dict:
    sigs_result = await db.execute(
        select(Signature).where(
            Signature.deal_id == esign.deal_id,
            Signature.document_id == esign.document_id,
        )
    )
    sigs = list(sigs_result.scalars().all())
    signer_ids = {s.signer_id for s in sigs}
    users_by_id: dict[int, User] = {}
    if signer_ids:
        user_res = await db.execute(select(User).where(User.id.in_(signer_ids)))
        users_by_id = {u.id: u for u in user_res.scalars().all()}

    doc = await db.get(Document, esign.document_id)
    return {
        "id": esign.id,
        "deal_id": esign.deal_id,
        "document_id": esign.document_id,
        "initiated_by": esign.initiated_by,
        "status": esign.status,
        "admin_notes": esign.admin_notes,
        "initiated_at": esign.initiated_at,
        "completed_at": esign.completed_at,
        "created_at": esign.created_at,
        "updated_at": esign.updated_at,
        "signed_by": [s.signer_id for s in sigs if s.status == SignatureStatus.SIGNED],
        "rejected_by": [s.signer_id for s in sigs if s.status == SignatureStatus.REJECTED],
        "signatures": [
            {
                "signer_id": s.signer_id,
                "signer_email": users_by_id[s.signer_id].email if s.signer_id in users_by_id else None,
                "status": s.status,
                "document_hash": s.document_hash,
                "rejection_reason": s.rejection_reason,
                "signed_at": s.signed_at,
            }
            for s in sigs
        ],
        "document_name": doc.file_name if doc else "",
        "document_doc_type": doc.doc_type.value if doc else "",
    }


async def _get_deal_or_403(deal_id: int, user: User, db: AsyncSession) -> Deal:
    deal = await db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deal not found.")
    if user.role != UserRole.ADMIN and user.id not in {deal.seller_id, deal.buyer_id}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied.")
    return deal


# ===========================================================================
# Admin endpoints
# ===========================================================================


@admin_router.get("/deals", response_model=list[AdminDealSummaryOut])
async def admin_list_deals(
    status_filter: DealStatus | None = Query(default=None, alias="status"),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List all deals with patent, party, NDA, document-request, and e-sign status."""
    query = select(Deal).order_by(Deal.updated_at.desc())
    if status_filter is not None:
        query = query.where(Deal.status == status_filter)
    deals = list((await db.execute(query)).scalars().all())

    rows: list[dict] = []
    for deal in deals:
        patent = await db.get(Patent, deal.patent_id)
        seller = await db.get(User, deal.seller_id)
        buyer = await db.get(User, deal.buyer_id)
        nda = await get_nda_document(db, deal.id)
        signer_ids = await get_nda_signer_ids(db, deal.id, nda.id) if nda is not None else set()

        doc_count = (
            await db.execute(
                select(func.count(Document.id)).where(Document.deal_id == deal.id)
            )
        ).scalar_one()
        pending_reqs = (
            await db.execute(
                select(func.count(DocumentRequest.id)).where(
                    DocumentRequest.deal_id == deal.id,
                    DocumentRequest.status == DocRequestStatus.PENDING,
                )
            )
        ).scalar_one()
        latest_esign = (
            await db.execute(
                select(ESignRequest)
                .where(ESignRequest.deal_id == deal.id)
                .order_by(ESignRequest.created_at.desc())
                .limit(1)
            )
        ).scalars().first()

        rows.append(
            {
                "id": deal.id,
                "patent_id": deal.patent_id,
                "seller_id": deal.seller_id,
                "buyer_id": deal.buyer_id,
                "status": deal.status,
                "price_cents": deal.price_cents,
                "currency": deal.currency,
                "notes": deal.notes,
                "created_at": deal.created_at,
                "updated_at": deal.updated_at,
                "patent_title": patent.title if patent else "Unknown patent",
                "patent_status": patent.status.value if patent else "unknown",
                "nda_document_id": nda.id if nda is not None else None,
                "nda_signed_by": sorted(signer_ids),
                "nda_complete": {deal.seller_id, deal.buyer_id}.issubset(signer_ids),
                "seller_email": seller.email if seller else None,
                "buyer_email": buyer.email if buyer else None,
                "document_count": doc_count,
                "pending_doc_requests": pending_reqs,
                "esign_status": latest_esign.status if latest_esign else None,
            }
        )
    return rows


@admin_router.post(
    "/deals/{deal_id}/esign-requests",
    response_model=ESignRequestOut,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_esign(
    deal_id: int,
    body: ESignRequestCreate,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Admin creates an e-sign request for a shared deal agreement document.
    Moves deal from NEGOTIATING -> PENDING_SIGNATURE while keeping e-sign in PENDING_ADMIN
    until admin explicitly initiates it to parties.
    """
    deal = await db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deal not found.")
    if deal.status not in {DealStatus.NEGOTIATING, DealStatus.PENDING_SIGNATURE}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Deal must be NEGOTIATING or PENDING_SIGNATURE (is '{deal.status.value}').",
        )
    if not await has_completed_nda(db, deal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "NDA must be fully signed before creating an e-sign request.",
        )

    doc = await db.get(Document, body.document_id)
    if doc is None or doc.deal_id != deal.id:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Document not found or not attached to this deal.",
        )
    if doc.doc_type == DocumentType.NDA:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "NDA uses the NDA signing step; select a deal agreement document for e-sign.",
        )

    existing = await db.execute(
        select(ESignRequest).where(
            ESignRequest.deal_id == deal.id,
            ESignRequest.document_id == body.document_id,
            ESignRequest.status.in_([ESignStatus.PENDING_ADMIN, ESignStatus.PENDING_PARTIES]),
        )
    )
    if existing.scalars().first() is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "An active e-sign request already exists for this document.",
        )

    esign = ESignRequest(
        deal_id=deal.id,
        document_id=body.document_id,
        initiated_by=_admin.id,
        status=ESignStatus.PENDING_ADMIN,
        admin_notes=body.admin_notes,
    )
    db.add(esign)
    deal.status = DealStatus.PENDING_SIGNATURE

    await db.flush()
    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="esign_request",
        resource_id=esign.id,
        action="create",
        detail=f"Admin created e-sign request for document #{body.document_id} ('{doc.file_name}') in deal #{deal.id}",
        request=request,
    )
    await db.commit()
    await db.refresh(esign)
    return await build_esign_out(esign, db)


@admin_router.get(
    "/deals/{deal_id}/esign-requests",
    response_model=list[ESignRequestOut],
)
async def admin_list_esign(
    deal_id: int,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Admin lists all e-sign requests for a deal."""
    result = await db.execute(
        select(ESignRequest)
        .where(ESignRequest.deal_id == deal_id)
        .order_by(ESignRequest.created_at.asc())
    )
    return [await build_esign_out(e, db) for e in result.scalars().all()]


@admin_router.get(
    "/esign-requests/{esign_id}",
    response_model=ESignRequestOut,
)
async def admin_get_esign(
    esign_id: int,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    esign = await _get_esign_or_404(esign_id, db)
    return await build_esign_out(esign, db)


@admin_router.post(
    "/esign-requests/{esign_id}/initiate",
    response_model=ESignRequestOut,
)
async def admin_initiate_esign(
    esign_id: int,
    request: Request,
    body: ESignInitiate | None = Body(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin initiates the e-sign: PENDING_ADMIN -> PENDING_PARTIES."""
    esign = await _get_esign_or_404(esign_id, db)
    if esign.status != ESignStatus.PENDING_ADMIN:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot initiate — status is '{esign.status.value}'.",
        )

    deal = await db.get(Deal, esign.deal_id)
    if deal is None or deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Deal is no longer active.")

    esign.status = ESignStatus.PENDING_PARTIES
    esign.initiated_at = datetime.now(timezone.utc)
    if body and body.admin_notes:
        esign.admin_notes = body.admin_notes

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="esign_request",
        resource_id=esign.id,
        action="initiate",
        detail=f"Admin initiated e-sign #{esign.id} for deal #{esign.deal_id}; parties may now sign.",
        request=request,
    )
    await db.commit()
    await db.refresh(esign)
    return await build_esign_out(esign, db)


@admin_router.post(
    "/esign-requests/{esign_id}/cancel",
    response_model=ESignRequestOut,
)
async def admin_cancel_esign(
    esign_id: int,
    request: Request,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin cancels an active e-sign request."""
    esign = await _get_esign_or_404(esign_id, db)
    if esign.status in {ESignStatus.COMPLETED, ESignStatus.CANCELLED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot cancel — status is '{esign.status.value}'.",
        )
    esign.status = ESignStatus.CANCELLED

    deal = await db.get(Deal, esign.deal_id)
    if deal and deal.status == DealStatus.PENDING_SIGNATURE:
        other_active = await db.execute(
            select(ESignRequest).where(
                ESignRequest.deal_id == deal.id,
                ESignRequest.id != esign.id,
                ESignRequest.status.in_([ESignStatus.PENDING_ADMIN, ESignStatus.PENDING_PARTIES]),
            )
        )
        if other_active.scalars().first() is None:
            deal.status = DealStatus.NEGOTIATING

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="esign_request",
        resource_id=esign.id,
        action="cancel",
        detail=f"Admin cancelled e-sign request #{esign.id} for deal #{esign.deal_id}.",
        request=request,
    )
    await db.commit()
    await db.refresh(esign)
    return await build_esign_out(esign, db)


@admin_router.post(
    "/deals/{deal_id}/complete",
    response_model=DealSummaryOut,
)
async def admin_complete_deal(
    deal_id: int,
    request: Request,
    body: DealCompleteRequest | None = Body(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Complete a SIGNED deal:
      - Requires deal.status == SIGNED, NDA complete, and a COMPLETED e-sign request
      - Transitions deal.status -> COMPLETED
      - Transitions patent.status -> SOLD (automatically removes patent from search)
      - Cancels competing open deals on the same patent
      - Records audit trail for both deal completion and patent sold
    """
    deal = await db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deal not found.")
    if deal.status != DealStatus.SIGNED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Deal must be in 'signed' status to complete (is '{deal.status.value}').",
        )
    if not await has_completed_nda(db, deal):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "NDA signatures must be complete before closing the deal.",
        )

    completed_esign = (
        await db.execute(
            select(ESignRequest).where(
                ESignRequest.deal_id == deal.id,
                ESignRequest.status == ESignStatus.COMPLETED,
            )
        )
    ).scalars().first()
    if completed_esign is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "An admin-overseen e-sign request must be completed before closing the deal.",
        )

    patent = await db.get(Patent, deal.patent_id)
    if patent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Associated patent not found.")
    if patent.status == PatentStatus.SOLD:
        raise HTTPException(status.HTTP_409_CONFLICT, "Patent has already been marked as sold.")
    if patent.status != PatentStatus.LISTED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Associated patent must be 'listed' to complete deal (is '{patent.status.value}').",
        )

    if body is not None:
        if body.price_cents is not None:
            deal.price_cents = body.price_cents
        if body.currency is not None:
            deal.currency = body.currency
        if body.notes is not None:
            deal.notes = body.notes

    deal.status = DealStatus.COMPLETED
    patent.status = PatentStatus.SOLD

    # Auto-cancel competing open deals for the same patent.
    competing_deals = (
        await db.execute(
            select(Deal).where(
                Deal.patent_id == patent.id,
                Deal.id != deal.id,
                Deal.status.in_(
                    [
                        DealStatus.INITIATED,
                        DealStatus.NEGOTIATING,
                        DealStatus.PENDING_SIGNATURE,
                        DealStatus.SIGNED,
                    ]
                ),
            )
        )
    ).scalars().all()
    for other in competing_deals:
        other.status = DealStatus.CANCELLED
        active_esigns = (
            await db.execute(
                select(ESignRequest).where(
                    ESignRequest.deal_id == other.id,
                    ESignRequest.status.in_([ESignStatus.PENDING_ADMIN, ESignStatus.PENDING_PARTIES]),
                )
            )
        ).scalars().all()
        for active in active_esigns:
            active.status = ESignStatus.CANCELLED
        record_audit_log(
            db,
            actor_id=_admin.id,
            resource_type="deal",
            resource_id=other.id,
            action="auto_cancel",
            detail=f"Auto-cancelled deal #{other.id} because patent #{patent.id} was sold via deal #{deal.id}.",
            request=request,
        )

    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="deal",
        resource_id=deal.id,
        action="complete",
        detail=f"Admin completed deal #{deal.id} using e-sign #{completed_esign.id}; patent #{patent.id} sold.",
        request=request,
    )
    record_audit_log(
        db,
        actor_id=_admin.id,
        resource_type="patent",
        resource_id=patent.id,
        action="mark_sold",
        detail=f"Patent #{patent.id} transitioned LISTED -> SOLD upon completion of deal #{deal.id} and removed from search.",
        request=request,
    )

    await db.commit()
    await db.refresh(deal)

    nda = await get_nda_document(db, deal.id)
    signer_ids = await get_nda_signer_ids(db, deal.id, nda.id) if nda is not None else set()
    return {
        "id": deal.id,
        "patent_id": deal.patent_id,
        "seller_id": deal.seller_id,
        "buyer_id": deal.buyer_id,
        "status": deal.status,
        "price_cents": deal.price_cents,
        "currency": deal.currency,
        "notes": deal.notes,
        "created_at": deal.created_at,
        "updated_at": deal.updated_at,
        "patent_title": patent.title,
        "nda_document_id": nda.id if nda is not None else None,
        "nda_signed_by": sorted(signer_ids),
        "nda_complete": {deal.seller_id, deal.buyer_id}.issubset(signer_ids),
    }


# ===========================================================================
# Party endpoints (seller / buyer)
# ===========================================================================


@party_router.get("/{esign_id}", response_model=ESignRequestOut)
async def get_esign_request(
    esign_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Get an e-sign request (must be a deal party or admin)."""
    esign = await _get_esign_or_404(esign_id, db)
    await _get_deal_or_403(esign.deal_id, user, db)
    return await build_esign_out(esign, db)


@party_router.post("/{esign_id}/sign", response_model=ESignRequestOut)
async def sign_esign_document(
    esign_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Seller or buyer signs the e-sign document.
    When both parties have signed, e-sign becomes COMPLETED and deal.status -> SIGNED.
    """
    esign = await _get_esign_or_404(esign_id, db)
    deal = await _get_deal_or_403(esign.deal_id, user, db)

    if user.id not in {deal.seller_id, deal.buyer_id}:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only deal parties (seller/buyer) can sign.",
        )
    if deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
        raise HTTPException(status.HTTP_409_CONFLICT, "This deal is no longer open for signing.")
    if esign.status != ESignStatus.PENDING_PARTIES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot sign — e-sign status is '{esign.status.value}'.",
        )

    existing_sig = await db.execute(
        select(Signature).where(
            Signature.deal_id == deal.id,
            Signature.document_id == esign.document_id,
            Signature.signer_id == user.id,
            Signature.status == SignatureStatus.SIGNED,
        )
    )
    if existing_sig.scalars().first() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "You have already signed this document.")

    doc = await db.get(Document, esign.document_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")
    path = resolve_document_path(doc.storage_url)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document file is unavailable.")
    document_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    pending_sig_result = await db.execute(
        select(Signature).where(
            Signature.deal_id == deal.id,
            Signature.document_id == esign.document_id,
            Signature.signer_id == user.id,
        )
    )
    sig = pending_sig_result.scalars().first()
    now = datetime.now(timezone.utc)
    if sig:
        sig.status = SignatureStatus.SIGNED
        sig.document_hash = document_hash
        sig.signed_at = now
        sig.rejection_reason = None
    else:
        sig = Signature(
            deal_id=deal.id,
            document_id=esign.document_id,
            signer_id=user.id,
            status=SignatureStatus.SIGNED,
            document_hash=document_hash,
            signed_at=now,
        )
        db.add(sig)

    await db.flush()

    all_sigs = await db.execute(
        select(Signature).where(
            Signature.deal_id == deal.id,
            Signature.document_id == esign.document_id,
            Signature.status == SignatureStatus.SIGNED,
        )
    )
    signed_ids = {s.signer_id for s in all_sigs.scalars().all()}

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="esign_request",
        resource_id=esign.id,
        action="sign",
        detail=f"Party #{user.id} signed document #{esign.document_id} ('{doc.file_name}'); SHA-256={document_hash}.",
        request=request,
    )

    if {deal.seller_id, deal.buyer_id}.issubset(signed_ids):
        esign.status = ESignStatus.COMPLETED
        esign.completed_at = now
        deal.status = DealStatus.SIGNED
        record_audit_log(
            db,
            actor_id=user.id,
            resource_type="deal",
            resource_id=deal.id,
            action="deal_signed",
            detail=f"Both parties signed e-sign #{esign.id}; deal #{deal.id} transitioned to SIGNED.",
            request=request,
        )

    await db.commit()
    await db.refresh(esign)
    return await build_esign_out(esign, db)


@party_router.post("/{esign_id}/reject", response_model=ESignRequestOut)
async def reject_esign_document(
    esign_id: int,
    body: ESignReject,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Seller or buyer declines signing the document with a reason."""
    esign = await _get_esign_or_404(esign_id, db)
    deal = await _get_deal_or_403(esign.deal_id, user, db)

    if user.id not in {deal.seller_id, deal.buyer_id}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only deal parties can reject.")
    if esign.status != ESignStatus.PENDING_PARTIES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot reject — e-sign status is '{esign.status.value}'.",
        )

    existing_result = await db.execute(
        select(Signature).where(
            Signature.deal_id == deal.id,
            Signature.document_id == esign.document_id,
            Signature.signer_id == user.id,
        )
    )
    sig = existing_result.scalars().first()
    if sig:
        sig.status = SignatureStatus.REJECTED
        sig.rejection_reason = body.reason
        sig.signed_at = None
    else:
        db.add(
            Signature(
                deal_id=deal.id,
                document_id=esign.document_id,
                signer_id=user.id,
                status=SignatureStatus.REJECTED,
                rejection_reason=body.reason,
            )
        )

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="esign_request",
        resource_id=esign.id,
        action="reject",
        detail=f"Party #{user.id} rejected e-sign #{esign.id}. Reason: {body.reason}",
        request=request,
    )
    await db.commit()
    await db.refresh(esign)
    return await build_esign_out(esign, db)
