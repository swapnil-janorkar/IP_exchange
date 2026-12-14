"""
Patents CRUD API.

Ownership rule enforced throughout: a patent can only be edited by
its owner (or an admin), and only while it's in draft, rejected or awaiting information
status — once submitted, it's locked until the admin acts on it.
"""

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from pathlib import Path
from fastapi.responses import FileResponse
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
import uuid
from app.core.audit_service import record_audit_log
from app.core.database import get_db
from app.notifications.service import notify_patent
from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.rbac import require_role
from app.patents.models import Patent, PatentStatus
from app.patents.exchange_models import Document, DocumentType
from app.patents.schemas import (
    PatentCreate,
    PatentOut,
    PatentPublicOut,
    PatentSubmitForVerification,
    PatentUpdate,
)
from app.core.validators import validate_patent_document

router = APIRouter()

EDITABLE_STATUSES = {PatentStatus.DRAFT, PatentStatus.REJECTED, PatentStatus.ADDITIONAL_INFO_REQUESTED}

# Directory where proof documents are stored (relative to project root)
_UPLOAD_DIR = Path("documents") / "patents"
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


async def _get_owned_patent(patent_id: int, user: User, db: AsyncSession) -> Patent:
    """Fetch a patent and verify the current user may act on it (owner or admin)."""
    patent = await db.get(Patent, patent_id)
    if patent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patent not found")
    if patent.owner_id != user.id and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your patent")
    return patent


@router.post("", response_model=PatentOut, status_code=status.HTTP_201_CREATED)
async def create_patent(
    body: PatentCreate,
    request: Request,
    user: User = Depends(require_role(UserRole.INNOVATOR)),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    patent = Patent(
        owner_id=user.id,
        title=body.title,
        description=body.description,
        keywords=body.keywords,
        status=PatentStatus.DRAFT,
    )
    db.add(patent)
    await db.flush()
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="create",
        detail=f"Created draft patent '{patent.title}'.",
        request=request,
    )
    await db.commit()
    await db.refresh(patent)
    return patent



@router.get("", response_model=list[PatentPublicOut])
async def browse_listed_patents(
    q: str | None = Query(default=None, min_length=2, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[Patent]:
    """
    Keyword-first patent search for organisations.

    Searches title, description, keywords and AI summary.
    Only LISTED patents are publicly discoverable.
    """

    return await search_listed(db, q, limit, offset)


async def search_listed(db: AsyncSession, q: str | None, limit: int, offset: int) -> list[Patent]:
    query = select(Patent).where(
        Patent.status == PatentStatus.LISTED
    )

    if q and q.strip():
        search_term = f"%{q.strip()}%"

        query = query.where(
            or_(
                Patent.title.ilike(search_term),
                Patent.description.ilike(search_term),
                Patent.keywords.ilike(search_term),
                Patent.ai_summary.ilike(search_term),
            )
        )

    query = (
        query
        .order_by(Patent.created_at.desc(), Patent.id.desc())
        .limit(limit)
        .offset(offset)
    )

    result = await db.execute(query)

    return list(result.scalars().all())



@router.get("/mine", response_model=list[PatentOut])
async def list_my_patents(
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role(UserRole.INNOVATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[Patent]:
    """All of the current user's patents, any status — their own dashboard."""
    result = await db.execute(
        select(Patent)
        .where(Patent.owner_id == user.id)
        .order_by(Patent.created_at.desc(), Patent.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


@router.get("/{patent_id}", response_model=PatentOut)
async def get_patent(
    patent_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    return await _get_owned_patent(patent_id, user, db)


@router.patch("/{patent_id}", response_model=PatentOut)
async def update_patent(
    patent_id: int,
    body: PatentUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot edit a patent in '{patent.status.value}' status",
        )

    updates = body.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(patent, field, value)

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="update",
        detail=f"Updated patent #{patent.id} fields: {', '.join(sorted(updates.keys())) or 'none'}.",
        request=request,
    )
    await db.commit()
    await db.refresh(patent)
    return patent


@router.post("/{patent_id}/upload-document", response_model=PatentOut)
async def upload_proof_document(
    patent_id: int,
    request: Request,
    file: UploadFile = File(
        ...,
        description="Patent proof document — PDF only, maximum 10 MB.",
    ),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """
    Upload a PDF proof document for a patent (draft, rejected or awaiting information status only).
    Multiple calls allowed — each PDF is stored and tracked in the documents table.

    Validation enforced server-side:
      • Format: PDF only (Content-Type must be application/pdf).
      • Size:   Maximum 10 MB.

    The file is saved to ``documents/patents/`` with a UUID-based name to
    prevent collisions. The ``proof_document_url`` on the patent record is
    updated to the latest upload. Additional documents are stored in the
    documents table for full multi-document support.
    """
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot upload a document for a patent in '{patent.status.value}' status",
        )

    # --- Read the file content first so we know the real byte count ---
    content: bytes = await file.read()
    content_type: str = file.content_type or ""
    original_filename: str = file.filename or "document.pdf"

    try:
        validate_patent_document(content_type=content_type, size_bytes=len(content))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    # --- Persist to disk ---
    safe_name = f"{uuid.uuid4().hex}.pdf"
    dest = _UPLOAD_DIR / safe_name
    dest.write_bytes(content)

    storage_url = f"/documents/patents/{safe_name}"

    # --- Update patent's main proof_document_url (backward compat) ---
    patent.proof_document_url = storage_url

    # --- Also record in the documents table (multi-doc support) ---
    doc = Document(
        owner_id=user.id,
        patent_id=patent.id,
        doc_type=DocumentType.PATENT_PROOF,
        file_name=original_filename,
        storage_url=storage_url,
        mime_type="application/pdf",
        size_bytes=len(content),
    )
    db.add(doc)
    await db.flush()
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=doc.id,
        action="upload",
        detail=f"Uploaded patent_proof '{original_filename}' for patent #{patent.id}.",
        request=request,
    )

    await db.commit()
    await db.refresh(patent)
    return patent


@router.get("/{patent_id}/documents")
async def list_patent_documents(
    patent_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """
    List all documents attached to a patent (owner or admin only).
    Returns all PDF proof documents uploaded for this patent.
    """
    # Check ownership/admin access
    await _get_owned_patent(patent_id, user, db)

    result = await db.execute(
        select(Document)
        .where(Document.patent_id == patent_id)
        .order_by(Document.created_at.asc())
    )
    docs = result.scalars().all()

    return [
        {
            "id": d.id,
            "file_name": d.file_name,
            "storage_url": d.storage_url,
            "mime_type": d.mime_type,
            "size_bytes": d.size_bytes,
            "doc_type": d.doc_type.value,
            "created_at": d.created_at.isoformat(),
        }
        for d in docs
    ]


@router.get("/{patent_id}/documents/{doc_id}/download")
async def download_proof(
    patent_id: int,
    doc_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_patent(patent_id, user, db)
    doc = await db.get(Document, doc_id)
    if not doc or doc.patent_id != patent_id or not doc.storage_url.startswith("/documents/patents/"):
        raise HTTPException(404, "Proof document not found")
    path = (_UPLOAD_DIR / Path(doc.storage_url).name).resolve()
    if path.parent != _UPLOAD_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Proof document unavailable")
    return FileResponse(path, media_type="application/pdf", filename=doc.file_name)


@router.delete("/{patent_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_patent_document(
    patent_id: int,
    doc_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a specific document from a patent (draft, rejected or awaiting information only)."""
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot delete a document while patent is in '{patent.status.value}' status",
        )

    doc = await db.get(Document, doc_id)
    if doc is None or doc.patent_id != patent_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")

    # Remove from disk if it exists
    if doc.storage_url:
        file_path = Path(".") / doc.storage_url.lstrip("/")
        file_path.unlink(missing_ok=True)

    # If this was the main proof_document_url, clear it or set to previous doc
    await db.delete(doc)
    await db.flush()

    # Recalculate proof_document_url from remaining docs
    remaining = await db.execute(
        select(Document)
        .where(Document.patent_id == patent_id)
        .order_by(Document.created_at.desc())
    )
    latest = remaining.scalars().first()
    patent.proof_document_url = latest.storage_url if latest else None

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=doc_id,
        action="delete",
        detail=f"Deleted proof document '{doc.file_name}' from patent #{patent_id}.",
        request=request,
    )
    await db.commit()


@router.post("/{patent_id}/submit", response_model=PatentOut)
async def submit_for_verification(
    patent_id: int,
    body: PatentSubmitForVerification,
    request: Request,
    user: User = Depends(require_role(UserRole.INNOVATOR)),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """Editable patent -> PENDING_VERIFICATION. Verification track picks it up from here.

    If body.proof_document_url is provided it updates the stored URL.
    If omitted the patent's existing proof_document_url (from upload-document)
    is used. At least one must be present — otherwise the submit is blocked.
    """
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot submit a patent in '{patent.status.value}' status",
        )

    # If a URL was supplied use it; otherwise keep the existing one.
    if body.proof_document_url:
        patent.proof_document_url = body.proof_document_url

    # Require at least one proof document on file.
    if not patent.proof_document_url:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "A proof document is required. Upload one first via POST /patents/{id}/upload-document.",
        )

    patent.status = PatentStatus.PENDING_VERIFICATION
    patent.rejection_reason = None

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="submit",
        detail=f"Submitted patent #{patent.id} ('{patent.title}') for admin verification.",
        request=request,
    )
    await notify_patent(db, patent)
    await db.commit()
    await db.refresh(patent)
    return patent



@router.delete("/{patent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_patent(
    patent_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    patent = await _get_owned_patent(patent_id, user, db)
    if patent.status not in {PatentStatus.DRAFT, PatentStatus.REJECTED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot delete a patent in '{patent.status.value}' status",
        )
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="delete",
        detail=f"Deleted patent #{patent.id} ('{patent.title}').",
        request=request,
    )
    await db.delete(patent)
    await db.commit()
