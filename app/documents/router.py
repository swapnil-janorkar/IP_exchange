from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.security import decode_doc_access_token
from app.core.audit_service import record_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.deals.service import get_nda_document, has_completed_nda, resolve_document_path
from app.documents.storage import (
    InvalidDocumentError,
    UploadTooLargeError,
    save_upload,
)
from app.notifications.service import notify_deal
from app.patents.exchange_models import Deal, DealStatus, Document, DocumentType
from app.patents.models import Patent

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post(
    "/upload",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("documents_upload", 30, 60))],
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    doc_type: DocumentType = Form(...),
    patent_id: str | None = Form(default=None),
    deal_id: str | None = Form(default=None),
    expires_in_hours: str | None = Form(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Convert optional form fields to integers, treating empty strings as None.
    try:
        patent_id = int(patent_id) if patent_id and patent_id.strip() else None
        deal_id = int(deal_id) if deal_id and deal_id.strip() else None
        expiry_hours = int(expires_in_hours) if expires_in_hours and expires_in_hours.strip() else None
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="patent_id, deal_id, and expires_in_hours must be valid integers.",
        ) from exc

    if patent_id is not None and patent_id <= 0:
        raise HTTPException(400, "patent_id must be a positive integer.")

    if deal_id is not None and deal_id <= 0:
        raise HTTPException(400, "deal_id must be a positive integer.")

    if expiry_hours is not None and (expiry_hours < 1 or expiry_hours > 8760):
        raise HTTPException(400, "expires_in_hours must be between 1 and 8760.")

    if patent_id is not None and deal_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Specify either patent_id or deal_id, not both.",
        )

    if doc_type == DocumentType.NDA and deal_id is None:
        raise HTTPException(
            status_code=400,
            detail="An NDA must be attached to a deal.",
        )

    if doc_type == DocumentType.NDA and expiry_hours is not None:
        raise HTTPException(
            status_code=400,
            detail="NDA documents cannot have an access expiry.",
        )

    if patent_id is not None:
        patent = await db.get(Patent, patent_id)

        if patent is None or patent.deleted_at is not None:
            raise HTTPException(404, "Patent not found.")

        if patent.owner_id != user.id and user.role != UserRole.ADMIN:
            raise HTTPException(
                403,
                "You cannot attach a document to this patent.",
            )

    if deal_id is not None:
        deal = await db.get(Deal, deal_id)

        if deal is None:
            raise HTTPException(404, "Deal not found.")

        if (
            user.id not in {deal.seller_id, deal.buyer_id}
            and user.role != UserRole.ADMIN
        ):
            raise HTTPException(
                403,
                "You cannot attach a document to this deal.",
            )

        if deal.status in {DealStatus.CANCELLED, DealStatus.COMPLETED}:
            raise HTTPException(
                409,
                f"You cannot attach documents to a {deal.status.value} deal.",
            )

        if doc_type == DocumentType.NDA:
            if user.id != deal.seller_id and user.role != UserRole.ADMIN:
                raise HTTPException(
                    403,
                    "Only the patent owner can upload the deal NDA.",
                )
            if await get_nda_document(db, deal.id) is not None:
                raise HTTPException(
                    409,
                    "An NDA has already been uploaded for this deal.",
                )
        elif not await has_completed_nda(db, deal):
            raise HTTPException(
                403,
                "Both parties must sign the NDA before deal documents can be shared.",
            )

    saved_path = None

    try:
        (
            storage_key,
            mime_type,
            size_bytes,
            saved_path,
            original_filename,
        ) = await save_upload(file)

        access_expires_at = (
            datetime.now(timezone.utc) + timedelta(hours=expiry_hours)
            if expiry_hours is not None
            else None
        )

        document = Document(
            owner_id=user.id,
            patent_id=patent_id,
            deal_id=deal_id,
            doc_type=doc_type,
            file_name=original_filename,
            storage_url=storage_key,
            mime_type=mime_type,
            size_bytes=size_bytes,
            access_expires_at=access_expires_at,
        )

        db.add(document)
        await db.flush()

        target_desc = f"deal #{deal_id}" if deal_id is not None else f"patent #{patent_id}"
        expiry_note = f" (expires {access_expires_at.isoformat()})" if access_expires_at else ""
        record_audit_log(
            db,
            actor_id=user.id,
            resource_type="document",
            resource_id=document.id,
            action="upload",
            detail=f"Uploaded {doc_type.value} document '{original_filename}' for {target_desc}{expiry_note}.",
            request=request,
        )

        if deal_id is not None:
            event = "nda_uploaded" if doc_type == DocumentType.NDA else "document_shared"
            await notify_deal(db, deal, event, user.id)
        await db.commit()

        await db.refresh(document)

        return {
            "id": document.id,
            "file_name": document.file_name,
            "doc_type": document.doc_type.value,
            "mime_type": document.mime_type,
            "size_bytes": document.size_bytes,
            "access_expires_at": document.access_expires_at,
            "created_at": document.created_at,
        }

    except UploadTooLargeError as exc:
        raise HTTPException(413, str(exc)) from exc

    except InvalidDocumentError as exc:
        raise HTTPException(400, str(exc)) from exc

    except Exception:
        await db.rollback()

        if saved_path is not None:
            saved_path.unlink(missing_ok=True)

        raise

    finally:
        await file.close()


@router.get(
    "/shared/{token}",
    dependencies=[Depends(rate_limit("documents_shared_download", 40, 60))],
)
async def download_via_timed_share_link(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    """
    Redeem a short-lived signed document download token.

    Enforces:
      - Signed JWT token validity & scope (`type="doc_access"`)
      - Document not soft-deleted and not expired (`410 Gone`)
      - Associated deal not cancelled and NDA complete (for non-NDA docs)
    """
    try:
        payload = decode_doc_access_token(token)
        doc_id = int(payload["doc_id"])
        deal_id = int(payload["deal_id"])
        issued_to = int(payload["sub"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc

    deal = await db.get(Deal, deal_id)
    document = await db.get(Document, doc_id)
    if deal is None or document is None or document.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found.")

    if document.deal_id != deal.id and document.patent_id != deal.patent_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not attached to deal.")

    is_deal_nda = document.deal_id == deal.id and document.doc_type == DocumentType.NDA
    if not is_deal_nda and (
        deal.status == DealStatus.CANCELLED or not await has_completed_nda(db, deal)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "NDA must remain complete to access shared documents.",
        )

    if document.access_expires_at is not None:
        exp = document.access_expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= datetime.now(timezone.utc):
            record_audit_log(
                db,
                actor_id=issued_to,
                resource_type="document",
                resource_id=document.id,
                action="download_via_share_link",
                outcome="failure",
                detail=f"Blocked timed download of expired document '{document.file_name}' on deal #{deal.id}.",
                request=request,
            )
            await db.commit()
            raise HTTPException(status.HTTP_410_GONE, "Document access has expired.")

    path = resolve_document_path(document.storage_url)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document is unavailable.")

    record_audit_log(
        db,
        actor_id=issued_to,
        resource_type="document",
        resource_id=document.id,
        action="download_via_share_link",
        detail=f"Downloaded '{document.file_name}' via timed share link on deal #{deal.id}.",
        request=request,
    )
    await db.commit()
    return FileResponse(path, media_type=document.mime_type, filename=document.file_name)
