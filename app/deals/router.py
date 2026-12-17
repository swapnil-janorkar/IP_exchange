from datetime import datetime, timedelta, timezone
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.security import create_doc_access_token
from app.core.audit_router import AuditLogOut, get_deal_audit_logs
from app.core.audit_service import record_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.notifications.service import notify_deal
from app.deals.esign_router import build_esign_out
from app.deals.service import (
    dashboard_deals,
    get_nda_document,
    get_nda_signer_ids,
    has_completed_nda,
    resolve_document_path,
)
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
    DealCreate,
    DealDetailOut,
    DealDocumentOut,
    DealSummaryOut,
    DocRequestCreate,
    DocRequestOut,
    DocRequestRespond,
    DocumentAccessUpdate,
    DocumentShareLinkOut,
    ESignRequestOut,
)
from app.patents.models import Patent, PatentStatus

router = APIRouter(prefix="/deals", tags=["deals"])


async def _get_authorized_deal(
    deal_id: int, user: User, db: AsyncSession
) -> Deal:
    deal = await db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deal not found.")
    if user.role != UserRole.ADMIN and user.id not in {
        deal.seller_id,
        deal.buyer_id,
    }:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot access this deal.")
    return deal


async def _deal_summary(deal: Deal, db: AsyncSession) -> dict:
    patent = await db.get(Patent, deal.patent_id)
    nda = await get_nda_document(db, deal.id)
    signer_ids = (
        await get_nda_signer_ids(db, deal.id, nda.id) if nda is not None else set()
    )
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
        "patent_title": patent.title if patent is not None else "Unknown patent",
        "nda_document_id": nda.id if nda is not None else None,
        "nda_signed_by": sorted(signer_ids),
        "nda_complete": {deal.seller_id, deal.buyer_id}.issubset(signer_ids),
    }


def _is_document_expired(document: Document) -> bool:
    if document.access_expires_at is None:
        return False
    exp = document.access_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp <= datetime.now(timezone.utc)


def _document_metadata(document: Document, deal_id: int) -> dict:
    return {
        "id": document.id,
        "file_name": document.file_name,
        "doc_type": document.doc_type,
        "mime_type": document.mime_type,
        "size_bytes": document.size_bytes,
        "created_at": document.created_at,
        "download_url": f"/deals/{deal_id}/documents/{document.id}/download",
        "access_expires_at": document.access_expires_at,
        "is_expired": _is_document_expired(document),
        "deleted_at": document.deleted_at,
    }


async def _serialize_doc_request(
    req: DocumentRequest,
    deal_id: int,
    db: AsyncSession,
) -> dict:
    requester = await db.get(User, req.requester_id)
    fulfilled_doc = (
        await db.get(Document, req.fulfilled_document_id)
        if req.fulfilled_document_id is not None
        else None
    )
    return {
        "id": req.id,
        "deal_id": req.deal_id,
        "requester_id": req.requester_id,
        "requester_email": requester.email if requester else None,
        "description": req.description,
        "requested_doc_type": req.requested_doc_type,
        "status": req.status,
        "declined_reason": req.declined_reason,
        "fulfilled_document_id": req.fulfilled_document_id,
        "fulfilled_document": (
            _document_metadata(fulfilled_doc, deal_id)
            if fulfilled_doc is not None
            else None
        ),
        "created_at": req.created_at,
        "updated_at": req.updated_at,
    }


@router.post("", response_model=DealSummaryOut, status_code=status.HTTP_201_CREATED)
async def express_interest(
    body: DealCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if user.role != UserRole.ORGANISATION:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only organisation accounts can express interest in patents.",
        )

    patent = await db.get(Patent, body.patent_id)
    if patent is None or patent.deleted_at is not None or patent.status != PatentStatus.LISTED:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Listed patent not found.")
    if patent.owner_id == user.id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "You cannot express interest in your own patent.",
        )
    if patent.owner.role != UserRole.INNOVATOR:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The listed patent owner must be an innovator to create a deal.",
        )

    existing_result = await db.execute(
        select(Deal).where(
            Deal.patent_id == patent.id,
            Deal.buyer_id == user.id,
            Deal.status != DealStatus.CANCELLED,
        )
    )
    existing_deal = existing_result.scalars().first()
    if existing_deal is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "You already have an active deal for this patent.",
        )

    deal = Deal(
        patent_id=patent.id,
        seller_id=patent.owner_id,
        buyer_id=user.id,
        status=DealStatus.INITIATED,
        price_cents=body.price_cents,
        currency=body.currency,
        notes=body.notes,
    )
    db.add(deal)
    await db.flush()
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="deal",
        resource_id=deal.id,
        action="express_interest",
        detail=f"Organisation expressed interest in patent {patent.id}.",
        request=request,
    )
    await notify_deal(db, deal, "interest", user.id)
    await db.commit()
    await db.refresh(deal)
    return await _deal_summary(deal, db)


@router.get("/mine", response_model=list[DealSummaryOut])
async def list_my_deals(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    query = select(Deal).order_by(Deal.updated_at.desc())
    if user.role != UserRole.ADMIN:
        query = query.where(
            or_(Deal.seller_id == user.id, Deal.buyer_id == user.id)
        )
    result = await db.execute(query)
    return await dashboard_deals(db, list(result.scalars()))


@router.get("/{deal_id}", response_model=DealDetailOut)
async def get_deal(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    deal = await _get_authorized_deal(deal_id, user, db)
    summary = await _deal_summary(deal, db)
    nda = await get_nda_document(db, deal.id)
    summary["nda_document"] = (
        _document_metadata(nda, deal.id) if nda is not None else None
    )
    return summary


@router.post("/{deal_id}/nda/sign", response_model=DealDetailOut)
async def sign_nda(
    deal_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    deal = await _get_authorized_deal(deal_id, user, db)
    if user.id not in {deal.seller_id, deal.buyer_id}:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only deal parties can sign the NDA."
        )
    if deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This deal is already {deal.status.value}.")

    nda = await get_nda_document(db, deal.id)
    if nda is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The patent owner must upload an NDA before it can be signed.",
        )

    path = resolve_document_path(nda.storage_url)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "NDA document is unavailable.")
    document_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    existing_result = await db.execute(
        select(Signature).where(
            Signature.deal_id == deal.id,
            Signature.document_id == nda.id,
            Signature.signer_id == user.id,
        )
    )
    existing_signature = existing_result.scalars().first()
    if existing_signature is not None:
        if existing_signature.status == SignatureStatus.SIGNED:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "You have already signed this NDA."
            )
        existing_signature.status = SignatureStatus.SIGNED
        existing_signature.document_hash = document_hash
        existing_signature.rejection_reason = None
        existing_signature.signed_at = datetime.now(timezone.utc)
    else:
        db.add(
            Signature(
                deal_id=deal.id,
                document_id=nda.id,
                signer_id=user.id,
                status=SignatureStatus.SIGNED,
                document_hash=document_hash,
                signed_at=datetime.now(timezone.utc),
            )
        )

    await db.flush()
    signer_ids = await get_nda_signer_ids(db, deal.id, nda.id)
    nda_now_complete = {deal.seller_id, deal.buyer_id}.issubset(signer_ids)
    if nda_now_complete and deal.status == DealStatus.INITIATED:
        deal.status = DealStatus.NEGOTIATING

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="deal",
        resource_id=deal.id,
        action="sign_nda",
        detail=f"Signed NDA document {nda.id}; SHA-256 {document_hash}.",
        request=request,
    )
    if nda_now_complete:
        record_audit_log(
            db,
            actor_id=user.id,
            resource_type="deal",
            resource_id=deal.id,
            action="nda_complete",
            detail=f"Both parties signed NDA; deal #{deal.id} unlocked document sharing and moved to NEGOTIATING.",
            request=request,
        )

    await notify_deal(db, deal, "nda_complete" if nda_now_complete else "nda_signed", user.id)
    await db.commit()
    await db.refresh(deal)
    summary = await _deal_summary(deal, db)
    summary["nda_document"] = _document_metadata(nda, deal.id)
    return summary


@router.get("/{deal_id}/documents", response_model=list[DealDocumentOut])
async def list_deal_documents(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    deal = await _get_authorized_deal(deal_id, user, db)
    nda = await get_nda_document(db, deal.id)

    if await has_completed_nda(db, deal) and deal.status != DealStatus.CANCELLED:
        query = select(Document).where(
            Document.deleted_at.is_(None),
            or_(Document.deal_id == deal.id, Document.patent_id == deal.patent_id),
        )
    elif nda is not None:
        query = select(Document).where(
            Document.deleted_at.is_(None),
            Document.deal_id == deal.id,
            Document.doc_type == DocumentType.NDA,
        )
    else:
        return []

    result = await db.execute(query.order_by(Document.created_at.asc()))
    return [_document_metadata(doc, deal.id) for doc in result.scalars().all()]


@router.get("/{deal_id}/documents/trash", response_model=list[DealDocumentOut])
async def list_deleted_deal_documents(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List soft-deleted deal documents (seller, uploader, or admin)."""
    deal = await _get_authorized_deal(deal_id, user, db)
    if user.id != deal.seller_id and user.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the seller or admin can view deal document trash.")
    result = await db.execute(
        select(Document)
        .where(Document.deal_id == deal.id, Document.deleted_at.is_not(None))
        .order_by(Document.deleted_at.desc())
    )
    return [_document_metadata(doc, deal.id) for doc in result.scalars().all()]


@router.get(
    "/{deal_id}/documents/{document_id}/download",
    dependencies=[Depends(rate_limit("deal_doc_download", 40, 60))],
)
async def download_deal_document(
    deal_id: int,
    document_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    deal = await _get_authorized_deal(deal_id, user, db)
    document = await db.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")

    is_deal_nda = (
        document.deal_id == deal.id and document.doc_type == DocumentType.NDA
    )
    is_attached_to_deal = (
        document.deal_id == deal.id or document.patent_id == deal.patent_id
    )
    if not is_attached_to_deal:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")
    if not is_deal_nda and (
        deal.status == DealStatus.CANCELLED
        or not await has_completed_nda(db, deal)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Both parties must sign the NDA before documents are shared.",
        )

    if _is_document_expired(document):
        record_audit_log(
            db,
            actor_id=user.id,
            resource_type="document",
            resource_id=document.id,
            action="download",
            outcome="failure",
            detail=f"Blocked download of expired document '{document.file_name}' via deal #{deal.id}.",
            request=request,
        )
        await db.commit()
        raise HTTPException(
            status.HTTP_410_GONE,
            "Document access has expired. Ask the owner or admin to extend access.",
        )

    path = resolve_document_path(document.storage_url)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document is unavailable.")

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=document.id,
        action="download",
        detail=f"Downloaded '{document.file_name}' ({document.doc_type.value}) via deal #{deal.id}.",
        request=request,
    )
    await db.commit()

    return FileResponse(
        path,
        media_type=document.mime_type,
        filename=document.file_name,
    )


@router.patch("/{deal_id}/documents/{document_id}/access", response_model=DealDocumentOut)
async def update_deal_document_access(
    deal_id: int,
    document_id: int,
    body: DocumentAccessUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Set, extend, or clear access expiry on a shared deal document (owner/seller/admin)."""
    deal = await _get_authorized_deal(deal_id, user, db)
    document = await db.get(Document, document_id)
    if (
        document is None
        or document.deleted_at is not None
        or (document.deal_id != deal.id and document.patent_id != deal.patent_id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")
    if document.doc_type == DocumentType.NDA:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "NDA access cannot be expired.")
    if user.role != UserRole.ADMIN and user.id not in {deal.seller_id, document.owner_id}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the document owner, seller, or admin can set expiry.")

    document.access_expires_at = (
        datetime.now(timezone.utc) + timedelta(hours=body.expires_in_hours)
        if body.expires_in_hours is not None
        else None
    )
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=document.id,
        action="update_access_expiry",
        detail=(
            f"Updated access expiry on '{document.file_name}' to {document.access_expires_at.isoformat()}."
            if document.access_expires_at
            else f"Removed access expiry restriction on '{document.file_name}'."
        ),
        request=request,
    )
    await db.commit()
    await db.refresh(document)
    return _document_metadata(document, deal.id)


@router.post("/{deal_id}/documents/{document_id}/share-link", response_model=DocumentShareLinkOut)
async def create_document_share_link(
    deal_id: int,
    document_id: int,
    request: Request,
    expires_in_minutes: int = Query(default=15, ge=1, le=1440),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Issue a short-lived signed download link scoped to a single NDA-unlocked document."""
    deal = await _get_authorized_deal(deal_id, user, db)
    document = await db.get(Document, document_id)
    if (
        document is None
        or document.deleted_at is not None
        or (document.deal_id != deal.id and document.patent_id != deal.patent_id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")

    is_deal_nda = document.deal_id == deal.id and document.doc_type == DocumentType.NDA
    if not is_deal_nda and (
        deal.status == DealStatus.CANCELLED or not await has_completed_nda(db, deal)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Both parties must sign the NDA before creating share links.",
        )
    if _is_document_expired(document):
        raise HTTPException(status.HTTP_410_GONE, "Document access has already expired.")

    capped_minutes = min(expires_in_minutes, settings.max_share_link_minutes)
    token, expires_at = create_doc_access_token(
        document_id=document.id,
        deal_id=deal.id,
        user_id=user.id,
        expires_minutes=capped_minutes,
    )
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=document.id,
        action="issue_share_link",
        detail=f"Issued {capped_minutes}m timed share link for '{document.file_name}' on deal #{deal.id}.",
        request=request,
    )
    await db.commit()
    return {
        "token": token,
        "share_url": f"/documents/shared/{token}",
        "expires_at": expires_at,
        "document_id": document.id,
    }


@router.delete("/{deal_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def soft_delete_deal_document(
    deal_id: int,
    document_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Soft-delete a non-NDA document attached directly to an open deal."""
    deal = await _get_authorized_deal(deal_id, user, db)
    if deal.status in {DealStatus.COMPLETED, DealStatus.CANCELLED}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot delete documents on a {deal.status.value} deal.")
    document = await db.get(Document, document_id)
    if document is None or document.deleted_at is not None or document.deal_id != deal.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deal document not found.")
    if document.doc_type == DocumentType.NDA:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot delete the deal NDA.")
    if user.role != UserRole.ADMIN and user.id not in {deal.seller_id, document.owner_id}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the document owner, seller, or admin can delete this document.")

    document.deleted_at = datetime.now(timezone.utc)
    document.deleted_by = user.id
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=document.id,
        action="soft_delete",
        detail=f"Moved deal document '{document.file_name}' on deal #{deal.id} to trash.",
        request=request,
    )
    await db.commit()


@router.post("/{deal_id}/documents/{document_id}/restore", response_model=DealDocumentOut)
async def restore_deal_document(
    deal_id: int,
    document_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Restore a soft-deleted deal document."""
    deal = await _get_authorized_deal(deal_id, user, db)
    document = await db.get(Document, document_id)
    if document is None or document.deal_id != deal.id or document.deleted_at is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deleted deal document not found.")
    if user.role != UserRole.ADMIN and user.id not in {deal.seller_id, document.owner_id}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied.")

    document.deleted_at = None
    document.deleted_by = None
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=document.id,
        action="restore",
        detail=f"Restored deal document '{document.file_name}' on deal #{deal.id}.",
        request=request,
    )
    await db.commit()
    await db.refresh(document)
    return _document_metadata(document, deal.id)


# ===========================================================================
# Document Requests  — buyer requests a document; seller approves/declines
# ===========================================================================


@router.post(
    "/{deal_id}/document-requests",
    response_model=DocRequestOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_document_request(
    deal_id: int,
    body: DocRequestCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Buyer (organisation) requests a specific document from the seller.
    Only allowed after NDA is fully signed and while the deal is open.
    """
    deal = await _get_authorized_deal(deal_id, user, db)

    if user.id != deal.buyer_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the buyer can request documents.",
        )
    if deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot request documents on a {deal.status.value} deal.",
        )
    if not await has_completed_nda(db, deal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Both parties must sign the NDA before requesting documents.",
        )

    doc_req = DocumentRequest(
        deal_id=deal.id,
        requester_id=user.id,
        description=body.description.strip(),
        requested_doc_type=body.requested_doc_type,
        status=DocRequestStatus.PENDING,
    )
    db.add(doc_req)
    await db.flush()
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document_request",
        resource_id=doc_req.id,
        action="create",
        detail=f"Buyer requested document for deal #{deal.id}: {doc_req.description[:120]}",
        request=request,
    )
    await notify_deal(db, deal, "document_requested", user.id)
    await db.commit()
    await db.refresh(doc_req)
    return await _serialize_doc_request(doc_req, deal.id, db)


@router.get(
    "/{deal_id}/document-requests",
    response_model=list[DocRequestOut],
)
async def list_document_requests(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List all document requests for a deal (visible to both parties + admin)."""
    deal = await _get_authorized_deal(deal_id, user, db)
    result = await db.execute(
        select(DocumentRequest)
        .where(DocumentRequest.deal_id == deal.id)
        .order_by(DocumentRequest.created_at.asc())
    )
    return [
        await _serialize_doc_request(req, deal.id, db)
        for req in result.scalars().all()
    ]


@router.patch(
    "/{deal_id}/document-requests/{req_id}/respond",
    response_model=DocRequestOut,
)
async def respond_to_document_request(
    deal_id: int,
    req_id: int,
    body: DocRequestRespond,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Seller approves (by linking an uploaded deal Document) or declines the request.
    Admin can also respond on behalf of the seller.
    """
    deal = await _get_authorized_deal(deal_id, user, db)

    if user.id != deal.seller_id and user.role != UserRole.ADMIN:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the seller or an admin can respond to document requests.",
        )
    if deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Deal is already {deal.status.value}.",
        )
    if not await has_completed_nda(db, deal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Both parties must sign the NDA before sharing requested documents.",
        )

    result = await db.execute(
        select(DocumentRequest).where(
            DocumentRequest.id == req_id,
            DocumentRequest.deal_id == deal.id,
        )
    )
    doc_req: DocumentRequest | None = result.scalars().first()
    if doc_req is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document request not found.")
    if doc_req.status != DocRequestStatus.PENDING:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Request already {doc_req.status.value}.",
        )

    role_label = "seller" if user.id == deal.seller_id else "admin"
    if body.action == "approve":
        if body.fulfilled_document_id is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "fulfilled_document_id is required when approving.",
            )
        fulfil_doc = await db.get(Document, body.fulfilled_document_id)
        if fulfil_doc is None or fulfil_doc.deleted_at is not None or (
            fulfil_doc.deal_id != deal.id and fulfil_doc.patent_id != deal.patent_id
        ):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "Document not found or not attached to this deal.",
            )
        if fulfil_doc.doc_type == DocumentType.NDA:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Cannot fulfill a document request with the NDA itself.",
            )
        doc_req.fulfilled_document_id = body.fulfilled_document_id
        doc_req.status = DocRequestStatus.APPROVED
        detail = (
            f"Request #{doc_req.id} approved by {role_label} with document "
            f"#{fulfil_doc.id} ('{fulfil_doc.file_name}')."
        )
    else:
        reason = body.declined_reason.strip() if body.declined_reason else None
        doc_req.declined_reason = reason
        doc_req.status = DocRequestStatus.DECLINED
        detail = f"Request #{doc_req.id} declined by {role_label}." + (
            f" Reason: {reason}" if reason else ""
        )

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document_request",
        resource_id=doc_req.id,
        action=body.action,
        detail=detail,
        request=request,
    )
    await notify_deal(db, deal, f"document_{doc_req.status.value}", user.id)
    await db.commit()
    await db.refresh(doc_req)
    return await _serialize_doc_request(doc_req, deal.id, db)


# ===========================================================================
# Deal E-Sign listing (parties + admin) & Deal cancellation & Audit Trail
# ===========================================================================


@router.get("/{deal_id}/esign-requests", response_model=list[ESignRequestOut])
async def list_deal_esign_requests(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List e-sign requests for a deal (visible to seller, buyer, and admin)."""
    deal = await _get_authorized_deal(deal_id, user, db)
    result = await db.execute(
        select(ESignRequest)
        .where(ESignRequest.deal_id == deal.id)
        .order_by(ESignRequest.created_at.asc())
    )
    return [await build_esign_out(e, db) for e in result.scalars().all()]


@router.post("/{deal_id}/cancel", response_model=DealSummaryOut)
async def cancel_deal(
    deal_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Cancel an open deal (buyer, seller, or admin) before completion."""
    deal = await _get_authorized_deal(deal_id, user, db)
    if deal.status in {DealStatus.COMPLETED, DealStatus.CANCELLED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot cancel a deal that is already '{deal.status.value}'.",
        )

    deal.status = DealStatus.CANCELLED
    active_esigns = (
        await db.execute(
            select(ESignRequest).where(
                ESignRequest.deal_id == deal.id,
                ESignRequest.status.in_([ESignStatus.PENDING_ADMIN, ESignStatus.PENDING_PARTIES]),
            )
        )
    ).scalars().all()
    for esign in active_esigns:
        esign.status = ESignStatus.CANCELLED

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="deal",
        resource_id=deal.id,
        action="cancel",
        detail=f"Deal #{deal.id} cancelled by user #{user.id}.",
        request=request,
    )
    await notify_deal(db, deal, "deal_cancelled", user.id)
    await db.commit()
    await db.refresh(deal)
    return await _deal_summary(deal, db)


@router.get("/{deal_id}/audit-logs", response_model=list[AuditLogOut])
async def list_deal_audit_logs(
    deal_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Chronological audit trail for all events belonging to a deal."""
    deal = await _get_authorized_deal(deal_id, user, db)
    return await get_deal_audit_logs(deal, db, is_admin=(user.role == UserRole.ADMIN))
