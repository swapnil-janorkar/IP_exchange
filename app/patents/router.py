"""
Patents CRUD API with multi-term ranked search and soft-delete recovery.

Ownership rule enforced throughout: a patent can only be edited by
its owner (or an admin), and only while it's in draft, rejected or awaiting information
status — once submitted, it's locked until the admin acts on it.
"""

from datetime import datetime, timezone
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.rbac import require_role
from app.core.audit_service import record_audit_log
from app.core.database import get_db
from app.core.validators import validate_patent_document
from app.notifications.service import notify_patent
from app.patents.exchange_models import Document, DocumentType
from app.patents.models import Patent, PatentStatus
from app.patents.schemas import (
    PatentCreate,
    PatentOut,
    PatentPublicOut,
    PatentSubmitForVerification,
    PatentUpdate,
)
from app.search.ranking import lexical_relevance, recency_boost, tokenize_query
from app.search.vector_index import vector_index

router = APIRouter()

EDITABLE_STATUSES = {PatentStatus.DRAFT, PatentStatus.REJECTED, PatentStatus.ADDITIONAL_INFO_REQUESTED}

# Directory where proof documents are stored (relative to project root)
_UPLOAD_DIR = Path("documents") / "patents"
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


async def _get_owned_patent(
    patent_id: int,
    user: User,
    db: AsyncSession,
    *,
    allow_deleted: bool = False,
) -> Patent:
    """Fetch a patent and verify the current user may act on it (owner or admin)."""
    patent = await db.get(Patent, patent_id)
    if patent is None or (not allow_deleted and patent.deleted_at is not None):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patent not found")
    if patent.owner_id != user.id and user.role != UserRole.ADMIN:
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
    Only active LISTED patents are publicly discoverable.
    """
    return await search_listed(db, q, limit, offset)


async def search_listed(db: AsyncSession, q: str | None, limit: int, offset: int) -> list[Patent]:
    query = select(Patent).where(
        Patent.status == PatentStatus.LISTED,
        Patent.deleted_at.is_(None),
    )

    clean_q = q.strip() if q else ""
    if clean_q:
        terms = tokenize_query(clean_q)
        if not terms:
            terms = [clean_q.lower()]
        term_filters = [
            or_(
                Patent.title.ilike(f"%{term}%"),
                Patent.description.ilike(f"%{term}%"),
                Patent.keywords.ilike(f"%{term}%"),
                Patent.ai_summary.ilike(f"%{term}%"),
            )
            for term in terms[:6]
        ]
        query = query.where(and_(*term_filters))
        candidate_limit = min(max((offset + limit) * 3, 60), 200)
        candidates = list(
            (await db.execute(query.order_by(Patent.created_at.desc(), Patent.id.desc()).limit(candidate_limit)))
            .scalars()
            .all()
        )
        candidates.sort(
            key=lambda p: (0.90 * lexical_relevance(p, clean_q) + 0.10 * recency_boost(p), p.id),
            reverse=True,
        )
        return candidates[offset : offset + limit]

    result = await db.execute(
        query.order_by(Patent.created_at.desc(), Patent.id.desc()).limit(limit).offset(offset)
    )
    return list(result.scalars().all())


@router.get("/mine", response_model=list[PatentOut])
async def list_my_patents(
    limit: int = Query(default=20, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role(UserRole.INNOVATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[Patent]:
    """All of the current user's active (non-deleted) patents."""
    result = await db.execute(
        select(Patent)
        .where(Patent.owner_id == user.id, Patent.deleted_at.is_(None))
        .order_by(Patent.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


@router.get("/trash", response_model=list[PatentOut])
async def list_deleted_patents(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Patent]:
    """List soft-deleted patents for recovery (own for innovator, all for admin)."""
    if user.role not in {UserRole.INNOVATOR, UserRole.ADMIN}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only innovators or admins can view trash.")
    query = select(Patent).where(Patent.deleted_at.is_not(None)).order_by(Patent.deleted_at.desc())
    if user.role != UserRole.ADMIN:
        query = query.where(Patent.owner_id == user.id)
    return list((await db.execute(query)).scalars().all())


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
    """Upload a PDF proof document for a patent (editable statuses only)."""
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot upload a document for a patent in '{patent.status.value}' status",
        )

    content: bytes = await file.read()
    content_type: str = file.content_type or ""
    original_filename: str = file.filename or "document.pdf"

    try:
        validate_patent_document(content_type=content_type, size_bytes=len(content))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    safe_name = f"{uuid.uuid4().hex}.pdf"
    dest = _UPLOAD_DIR / safe_name
    dest.write_bytes(content)

    storage_url = f"/documents/patents/{safe_name}"
    patent.proof_document_url = storage_url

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
    """List active documents attached to a patent (owner or admin only)."""
    await _get_owned_patent(patent_id, user, db)

    result = await db.execute(
        select(Document)
        .where(Document.patent_id == patent_id, Document.deleted_at.is_(None))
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


@router.get("/{patent_id}/documents/trash")
async def list_deleted_patent_documents(
    patent_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List soft-deleted proof documents on a patent for recovery."""
    await _get_owned_patent(patent_id, user, db, allow_deleted=True)
    result = await db.execute(
        select(Document)
        .where(Document.patent_id == patent_id, Document.deleted_at.is_not(None))
        .order_by(Document.deleted_at.desc())
    )
    return [
        {
            "id": d.id,
            "file_name": d.file_name,
            "storage_url": d.storage_url,
            "mime_type": d.mime_type,
            "size_bytes": d.size_bytes,
            "doc_type": d.doc_type.value,
            "deleted_at": d.deleted_at.isoformat() if d.deleted_at else None,
            "created_at": d.created_at.isoformat(),
        }
        for d in result.scalars().all()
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
    if (
        not doc
        or doc.deleted_at is not None
        or doc.patent_id != patent_id
        or not doc.storage_url.startswith("/documents/patents/")
    ):
        raise HTTPException(404, "Proof document not found")
    path = (_UPLOAD_DIR / Path(doc.storage_url).name).resolve()
    if path.parent != _UPLOAD_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Proof document unavailable")
    return FileResponse(path, media_type="application/pdf", filename=doc.file_name)


async def _recompute_patent_proof_url(patent: Patent, db: AsyncSession) -> None:
    remaining = await db.execute(
        select(Document)
        .where(Document.patent_id == patent.id, Document.deleted_at.is_(None))
        .order_by(Document.created_at.desc(), Document.id.desc())
    )
    latest = remaining.scalars().first()
    patent.proof_document_url = latest.storage_url if latest else None


@router.delete("/{patent_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_patent_document(
    patent_id: int,
    doc_id: int,
    request: Request,
    permanent: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Soft-delete (or permanently purge) a specific document from an editable patent."""
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot delete a document while patent is in '{patent.status.value}' status",
        )

    doc = await db.get(Document, doc_id)
    if doc is None or doc.patent_id != patent_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")

    if permanent:
        if doc.storage_url:
            (_UPLOAD_DIR / Path(doc.storage_url).name).unlink(missing_ok=True)
        await db.delete(doc)
        action = "purge_document"
        detail = f"Permanently purged proof document '{doc.file_name}' from patent #{patent_id}."
    else:
        if doc.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Document already in trash")
        doc.deleted_at = datetime.now(timezone.utc)
        doc.deleted_by = user.id
        action = "soft_delete"
        detail = f"Moved proof document '{doc.file_name}' from patent #{patent_id} to trash."

    await db.flush()
    await _recompute_patent_proof_url(patent, db)

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=doc_id,
        action=action,
        detail=detail,
        request=request,
    )
    await db.commit()


@router.post("/{patent_id}/documents/{doc_id}/restore")
async def restore_patent_document(
    patent_id: int,
    doc_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Restore a soft-deleted proof document on an editable patent."""
    patent = await _get_owned_patent(patent_id, user, db)
    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot restore a document while patent is in '{patent.status.value}' status",
        )
    doc = await db.get(Document, doc_id)
    if doc is None or doc.patent_id != patent_id or doc.deleted_at is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deleted document not found")

    doc.deleted_at = None
    doc.deleted_by = None
    await db.flush()
    await _recompute_patent_proof_url(patent, db)

    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="document",
        resource_id=doc.id,
        action="restore",
        detail=f"Restored proof document '{doc.file_name}' on patent #{patent_id}.",
        request=request,
    )
    await db.commit()
    return {
        "id": doc.id,
        "file_name": doc.file_name,
        "storage_url": doc.storage_url,
        "mime_type": doc.mime_type,
        "size_bytes": doc.size_bytes,
        "doc_type": doc.doc_type.value,
        "created_at": doc.created_at.isoformat(),
    }


@router.post("/{patent_id}/submit", response_model=PatentOut)
async def submit_for_verification(
    patent_id: int,
    body: PatentSubmitForVerification,
    request: Request,
    user: User = Depends(require_role(UserRole.INNOVATOR)),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """Editable patent -> PENDING_VERIFICATION."""
    patent = await _get_owned_patent(patent_id, user, db)

    if patent.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot submit a patent in '{patent.status.value}' status",
        )

    if body.proof_document_url:
        patent.proof_document_url = body.proof_document_url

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
    permanent: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Soft-delete a DRAFT/REJECTED patent (or permanently purge when permanent=true)."""
    patent = await _get_owned_patent(patent_id, user, db, allow_deleted=permanent)
    if patent.status not in {PatentStatus.DRAFT, PatentStatus.REJECTED}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot delete a patent in '{patent.status.value}' status",
        )

    if permanent:
        record_audit_log(
            db,
            actor_id=user.id,
            resource_type="patent",
            resource_id=patent.id,
            action="purge",
            detail=f"Permanently deleted patent #{patent.id} ('{patent.title}').",
            request=request,
        )
        await db.delete(patent)
        await db.commit()
        vector_index.remove_patent(patent_id)
        return

    patent.deleted_at = datetime.now(timezone.utc)
    patent.deleted_by = user.id
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="soft_delete",
        detail=f"Soft-deleted patent #{patent.id} ('{patent.title}').",
        request=request,
    )
    await db.commit()
    vector_index.remove_patent(patent_id)


@router.post("/{patent_id}/restore", response_model=PatentOut)
async def restore_patent(
    patent_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Patent:
    """Recover a soft-deleted patent back into active portfolio."""
    patent = await _get_owned_patent(patent_id, user, db, allow_deleted=True)
    if patent.deleted_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Patent is not deleted.")

    patent.deleted_at = None
    patent.deleted_by = None
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="patent",
        resource_id=patent.id,
        action="restore",
        detail=f"Restored soft-deleted patent #{patent.id} ('{patent.title}').",
        request=request,
    )
    await db.commit()
    await db.refresh(patent)
    vector_index.invalidate()
    return patent
