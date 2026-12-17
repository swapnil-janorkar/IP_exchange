"""
Pydantic request/response schemas for IP Exchange entities.

Covers: Document, Deal, Signature uploads/status updates.
Validation layer (MIME, size, currency, URL) applied at schema level.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.validators import (
    MAX_DOCUMENT_SIZE_BYTES,
    validate_currency,
    validate_mime_type,
    validate_url,
)
from app.patents.exchange_models import (
    DealStatus,
    DocRequestStatus,
    DocumentType,
    ESignStatus,
    SignatureStatus,
)


# ---------------------------------------------------------------------------
# Document schemas
# ---------------------------------------------------------------------------


class DocumentCreate(BaseModel):
    """Body for uploading a new document (URL already stored in object storage)."""

    file_name: str = Field(min_length=1, max_length=255)
    storage_url: str = Field(max_length=512)
    mime_type: str = Field(max_length=100)
    size_bytes: int = Field(gt=0, le=MAX_DOCUMENT_SIZE_BYTES)
    doc_type: DocumentType

    patent_id: int | None = None
    deal_id: int | None = None

    @field_validator("storage_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        return validate_url(v)

    @field_validator("mime_type")
    @classmethod
    def _validate_mime(cls, v: str) -> str:
        return validate_mime_type(v)


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int
    patent_id: int | None
    deal_id: int | None
    doc_type: DocumentType
    file_name: str
    storage_url: str
    mime_type: str
    size_bytes: int
    access_expires_at: datetime | None = None
    deleted_at: datetime | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Deal schemas
# ---------------------------------------------------------------------------


class DealCreate(BaseModel):
    patent_id: int
    # buyer_id is taken from the authenticated user's id — not in request body.
    price_cents: int | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", max_length=3)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str) -> str:
        return validate_currency(v)


class DealUpdate(BaseModel):
    status: DealStatus | None = None
    price_cents: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=3)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str | None) -> str | None:
        return validate_currency(v) if v else v


class DealOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patent_id: int
    seller_id: int
    buyer_id: int
    status: DealStatus
    price_cents: int | None
    currency: str
    notes: str | None
    created_at: datetime
    updated_at: datetime


class DealSummaryOut(DealOut):
    patent_title: str
    nda_document_id: int | None
    nda_signed_by: list[int]
    nda_complete: bool


class DealDocumentOut(BaseModel):
    id: int
    file_name: str
    doc_type: DocumentType
    mime_type: str
    size_bytes: int
    created_at: datetime
    download_url: str
    access_expires_at: datetime | None = None
    is_expired: bool = False
    deleted_at: datetime | None = None


class DocumentAccessUpdate(BaseModel):
    expires_in_hours: int | None = Field(
        default=None,
        ge=1,
        le=8760,
        description="Hours from now until access expires; null removes expiry",
    )


class DocumentShareLinkOut(BaseModel):
    token: str
    share_url: str
    expires_at: datetime
    document_id: int


class DealDetailOut(DealSummaryOut):
    nda_document: DealDocumentOut | None


# ---------------------------------------------------------------------------
# Signature schemas
# ---------------------------------------------------------------------------


class SignatureCreate(BaseModel):
    deal_id: int
    document_id: int
    # signer_id comes from authenticated user; not in request body.


class SignatureUpdate(BaseModel):
    """Used by the signer to accept or reject a signature request."""

    status: SignatureStatus
    document_hash: str | None = Field(
        default=None,
        max_length=64,
        description="SHA-256 hex-digest of the document signed",
    )
    rejection_reason: str | None = Field(default=None, max_length=1000)


class SignatureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    deal_id: int
    document_id: int
    signer_id: int
    status: SignatureStatus
    document_hash: str | None
    rejection_reason: str | None
    signed_at: datetime | None
    created_at: datetime


# ---------------------------------------------------------------------------
# Document Request schemas
# ---------------------------------------------------------------------------


class DocRequestCreate(BaseModel):
    description: str = Field(..., min_length=5, max_length=1000)
    requested_doc_type: DocumentType | None = None


class DocRequestRespond(BaseModel):
    action: str = Field(..., pattern="^(approve|decline)$")
    declined_reason: str | None = Field(default=None, max_length=1000)
    fulfilled_document_id: int | None = None


class DocRequestOut(BaseModel):
    id: int
    deal_id: int
    requester_id: int
    requester_email: str | None = None
    description: str
    requested_doc_type: DocumentType | None
    status: DocRequestStatus
    declined_reason: str | None
    fulfilled_document_id: int | None
    fulfilled_document: DealDocumentOut | None = None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# E-Sign & Deal Completion schemas
# ---------------------------------------------------------------------------


class ESignSignatureSummary(BaseModel):
    signer_id: int
    signer_email: str | None = None
    status: SignatureStatus
    document_hash: str | None = None
    rejection_reason: str | None = None
    signed_at: datetime | None = None


class ESignRequestCreate(BaseModel):
    document_id: int
    admin_notes: str | None = Field(default=None, max_length=2000)


class ESignInitiate(BaseModel):
    admin_notes: str | None = Field(default=None, max_length=2000)


class ESignReject(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


class ESignRequestOut(BaseModel):
    id: int
    deal_id: int
    document_id: int
    initiated_by: int
    status: ESignStatus
    admin_notes: str | None
    initiated_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    signed_by: list[int] = []
    rejected_by: list[int] = []
    signatures: list[ESignSignatureSummary] = []
    document_name: str = ""
    document_doc_type: str = ""


class DealCompleteRequest(BaseModel):
    price_cents: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=3)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str | None) -> str | None:
        return validate_currency(v) if v else v


class AdminDealSummaryOut(DealSummaryOut):
    patent_status: str
    seller_email: str | None = None
    buyer_email: str | None = None
    document_count: int = 0
    pending_doc_requests: int = 0
    esign_status: ESignStatus | None = None
    awaiting_admin: int = 0
    awaiting_parties: int = 0

