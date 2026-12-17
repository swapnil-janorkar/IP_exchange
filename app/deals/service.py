from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents import storage
from app.auth.models import User
from app.patents.exchange_models import (
    Deal, DocRequestStatus, Document, DocumentRequest, DocumentType,
    ESignRequest, ESignStatus, Signature, SignatureStatus,
)
from app.patents.exchange_schemas import DealOut
from app.patents.models import Patent


async def dashboard_deals(db: AsyncSession, deals: list[Deal], *, admin: bool = False) -> list[dict]:
    """Batch related rows for the polling endpoints, independent of portfolio size."""
    if not deals:
        return []
    ids = [deal.id for deal in deals]
    patents = {p.id: p for p in await db.execute(
        select(Patent.id, Patent.title, Patent.status).where(Patent.id.in_({d.patent_id for d in deals}))
    )}
    docs = select(Document.deal_id, Document.id, Document.doc_type).where(
        Document.deal_id.in_(ids),
        Document.deleted_at.is_(None),
    )
    if not admin:
        docs = docs.where(Document.doc_type == DocumentType.NDA)
    nda_ids, counts = {}, Counter()
    for deal_id, doc_id, kind in await db.execute(docs.order_by(Document.created_at, Document.id)):
        counts[deal_id] += 1
        if kind == DocumentType.NDA:
            nda_ids[deal_id] = doc_id
    signed = defaultdict(set)
    for doc_id, signer_id in await db.execute(select(Signature.document_id, Signature.signer_id).where(
        Signature.document_id.in_(list(nda_ids.values())), Signature.status == SignatureStatus.SIGNED,
    )):
        signed[doc_id].add(signer_id)

    if admin:
        parties = {uid for d in deals for uid in (d.seller_id, d.buyer_id)}
        emails = dict((await db.execute(select(User.id, User.email).where(User.id.in_(parties)))).all())
        pending = Counter(await db.scalars(select(DocumentRequest.deal_id).where(
            DocumentRequest.deal_id.in_(ids), DocumentRequest.status == DocRequestStatus.PENDING,
        )))
        statuses = defaultdict(list)
        for deal_id, status in await db.execute(
            select(ESignRequest.deal_id, ESignRequest.status).where(ESignRequest.deal_id.in_(ids))
            .order_by(ESignRequest.id.desc())
        ):
            statuses[deal_id].append(status)

    rows = []
    for deal in deals:
        patent = patents.get(deal.patent_id)
        nda = nda_ids.get(deal.id)
        signers = signed[nda]
        row = DealOut.model_validate(deal).model_dump()
        row.update(
            patent_title=patent.title if patent else "Unknown patent",
            nda_document_id=nda, nda_signed_by=sorted(signers),
            nda_complete={deal.seller_id, deal.buyer_id}.issubset(signers),
        )
        if admin:
            requests = statuses[deal.id]
            row.update(
                patent_status=patent.status.value if patent else "unknown",
                seller_email=emails.get(deal.seller_id), buyer_email=emails.get(deal.buyer_id),
                document_count=counts[deal.id], pending_doc_requests=pending[deal.id],
                esign_status=requests[0] if requests else None,
                awaiting_admin=requests.count(ESignStatus.PENDING_ADMIN),
                awaiting_parties=requests.count(ESignStatus.PENDING_PARTIES),
            )
        rows.append(row)
    return rows


async def get_nda_document(db: AsyncSession, deal_id: int) -> Document | None:
    result = await db.execute(
        select(Document)
        .where(
            Document.deal_id == deal_id,
            Document.doc_type == DocumentType.NDA,
            Document.deleted_at.is_(None),
        )
        .order_by(Document.created_at.desc())
        .limit(1)
    )
    return result.scalars().first()


async def get_nda_signer_ids(
    db: AsyncSession, deal_id: int, document_id: int
) -> set[int]:
    result = await db.execute(
        select(Signature.signer_id).where(
            Signature.deal_id == deal_id,
            Signature.document_id == document_id,
            Signature.status == SignatureStatus.SIGNED,
        )
    )
    return set(result.scalars().all())


async def has_completed_nda(db: AsyncSession, deal: Deal) -> bool:
    document = await get_nda_document(db, deal.id)
    if document is None:
        return False
    signers = await get_nda_signer_ids(db, deal.id, document.id)
    return {deal.seller_id, deal.buyer_id}.issubset(signers)


def resolve_document_path(storage_url: str) -> Path:
    """Resolve local document keys while preventing paths outside managed storage."""
    project_root = Path(__file__).resolve().parents[2]
    upload_root = storage.UPLOAD_DIR.resolve()

    if storage_url.startswith(("/", "\\")):
        candidate = (project_root / storage_url.lstrip("/\\")).resolve()
    else:
        candidate = (upload_root / storage_url).resolve()

    for root in (upload_root, project_root.resolve()):
        try:
            candidate.relative_to(root)
            return candidate
        except ValueError:
            continue

    raise ValueError("Document path is outside managed storage.")
