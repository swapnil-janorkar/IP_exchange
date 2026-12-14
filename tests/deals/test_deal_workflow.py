import pytest
import pytest_asyncio

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.core.database import get_db
from app.documents import storage
from app.main import app
from app.patents.exchange_models import Document, DocumentType
from app.patents.models import Patent, PatentStatus


@pytest_asyncio.fixture
async def deal_workflow_client(
    db_session: AsyncSession, tmp_path, monkeypatch
):
    innovator = User(
        email="seller@example.com",
        password_hash="test",
        role=UserRole.INNOVATOR,
        is_active=True,
        is_verified=True,
    )
    organisation = User(
        email="buyer@example.com",
        password_hash="test",
        role=UserRole.ORGANISATION,
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([innovator, organisation])
    await db_session.flush()

    patent = Patent(
        owner_id=innovator.id,
        title="Listed test patent",
        description="A patent used to test the deal workflow.",
        keywords="test",
        status=PatentStatus.LISTED,
    )
    db_session.add(patent)
    await db_session.commit()
    await db_session.refresh(patent)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(storage, "UPLOAD_DIR", upload_dir)

    identity = {"user": organisation}

    async def override_get_db():
        yield db_session

    async def override_get_current_user():
        return identity["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, identity, innovator, organisation, patent, upload_dir

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_interest_creates_deal_and_blocks_duplicate(
    deal_workflow_client, db_session: AsyncSession
):
    client, identity, _, organisation, patent, _ = deal_workflow_client

    response = await client.post("/deals", json={"patent_id": patent.id})

    assert response.status_code == 201, response.text
    deal = response.json()
    assert deal["buyer_id"] == organisation.id
    assert deal["seller_id"] == patent.owner_id
    assert deal["nda_complete"] is False

    duplicate = await client.post("/deals", json={"patent_id": patent.id})
    assert duplicate.status_code == 409

    outsider = User(
        email="outsider@example.com",
        password_hash="test",
        role=UserRole.ORGANISATION,
        is_active=True,
        is_verified=True,
    )
    db_session.add(outsider)
    await db_session.commit()
    identity["user"] = outsider

    hidden_deal = await client.get(f"/deals/{deal['id']}")
    assert hidden_deal.status_code == 403

@pytest.mark.asyncio
async def test_nda_is_required_for_document_access_and_both_parties_sign(
    deal_workflow_client, db_session: AsyncSession
):
    client, identity, innovator, organisation, patent, upload_dir = (
        deal_workflow_client
    )
    deal_response = await client.post("/deals", json={"patent_id": patent.id})
    assert deal_response.status_code == 201, deal_response.text
    deal_id = deal_response.json()["id"]

    patent_file = upload_dir / "technical-notes.txt"
    patent_file.write_text("Confidential technical details", encoding="utf-8")
    patent_document = Document(
        owner_id=innovator.id,
        patent_id=patent.id,
        doc_type=DocumentType.OTHER,
        file_name="technical-notes.txt",
        storage_url="technical-notes.txt",
        mime_type="text/plain",
        size_bytes=30,
    )
    db_session.add(patent_document)
    await db_session.commit()
    await db_session.refresh(patent_document)

    blocked_download = await client.get(
        f"/deals/{deal_id}/documents/{patent_document.id}/download"
    )
    assert blocked_download.status_code == 403

    blocked_upload = await client.post(
        "/documents/upload",
        data={"doc_type": "other", "deal_id": str(deal_id)},
        files={"file": ("draft.txt", b"private", "text/plain")},
    )
    assert blocked_upload.status_code == 403

    identity["user"] = innovator
    nda_upload = await client.post(
        "/documents/upload",
        data={"doc_type": "nda", "deal_id": str(deal_id)},
        files={"file": ("nda.txt", b"Approved NDA terms", "text/plain")},
    )
    assert nda_upload.status_code == 201, nda_upload.text
    nda_id = nda_upload.json()["id"]

    identity["user"] = organisation
    visible_before_signing = await client.get(f"/deals/{deal_id}/documents")
    assert visible_before_signing.status_code == 200
    assert [doc["id"] for doc in visible_before_signing.json()] == [nda_id]

    nda_download = await client.get(
        f"/deals/{deal_id}/documents/{nda_id}/download"
    )
    assert nda_download.status_code == 200
    assert nda_download.content == b"Approved NDA terms"

    buyer_signature = await client.post(f"/deals/{deal_id}/nda/sign")
    assert buyer_signature.status_code == 200, buyer_signature.text
    assert buyer_signature.json()["nda_complete"] is False

    identity["user"] = innovator
    seller_signature = await client.post(f"/deals/{deal_id}/nda/sign")
    assert seller_signature.status_code == 200, seller_signature.text
    assert seller_signature.json()["nda_complete"] is True
    assert seller_signature.json()["status"] == "negotiating"

    identity["user"] = organisation
    shared_documents = await client.get(f"/deals/{deal_id}/documents")
    assert shared_documents.status_code == 200
    assert {doc["id"] for doc in shared_documents.json()} == {
        nda_id,
        patent_document.id,
    }

    patent_download = await client.get(
        f"/deals/{deal_id}/documents/{patent_document.id}/download"
    )
    assert patent_download.status_code == 200
    assert patent_download.content == b"Confidential technical details"


@pytest.mark.asyncio
async def test_only_organisation_can_express_interest(deal_workflow_client):
    client, identity, innovator, _, patent, _ = deal_workflow_client
    identity["user"] = innovator

    response = await client.post("/deals", json={"patent_id": patent.id})

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_full_deal_lifecycle_doc_requests_esign_completion_and_audit_trail(
    deal_workflow_client, db_session: AsyncSession
):
    """
    End-to-end verification of:
      1. NDA gating & signing
      2. Document request / share after NDA (approve + decline + download)
      3. Admin-overseen e-sign flow (create -> initiate -> reject/sign -> completed)
      4. Deal completion -> patent SOLD & removed from search (keyword + semantic) & competing deal cancelled
      5. Audit trail recorded for every step
    """
    import json
    from app.patents.exchange_models import Embedding

    client, identity, innovator, organisation, patent, _ = deal_workflow_client

    admin = User(
        email="admin-oversight@example.com",
        password_hash="test",
        role=UserRole.ADMIN,
        is_active=True,
        is_verified=True,
    )
    competing_org = User(
        email="competing-org@example.com",
        password_hash="test",
        role=UserRole.ORGANISATION,
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([admin, competing_org])
    await db_session.commit()
    await db_session.refresh(admin)
    await db_session.refresh(competing_org)

    # Give the patent a real non-zero embedding to verify semantic search exclusion after SOLD
    db_session.add(
        Embedding(
            source_type="patent",
            source_id=patent.id,
            model_name="text-embedding-3-small",
            vector_json=json.dumps([0.5] + [0.0] * 1535),
        )
    )
    await db_session.commit()

    # 1. Both buyers express interest (main deal + competing deal)
    identity["user"] = organisation
    deal_resp = await client.post("/deals", json={"patent_id": patent.id})
    assert deal_resp.status_code == 201, deal_resp.text
    deal_id = deal_resp.json()["id"]

    identity["user"] = competing_org
    competing_resp = await client.post("/deals", json={"patent_id": patent.id})
    assert competing_resp.status_code == 201, competing_resp.text
    competing_deal_id = competing_resp.json()["id"]

    # Document request blocked before NDA
    identity["user"] = organisation
    pre_nda_req = await client.post(
        f"/deals/{deal_id}/document-requests",
        json={"description": "Please share USPTO filing docs"},
    )
    assert pre_nda_req.status_code == 403

    # Upload & sign NDA by both parties
    identity["user"] = innovator
    nda_up = await client.post(
        "/documents/upload",
        data={"doc_type": "nda", "deal_id": str(deal_id)},
        files={"file": ("mutual-nda.txt", b"Mutual NDA Content", "text/plain")},
    )
    assert nda_up.status_code == 201, nda_up.text
    nda_id = nda_up.json()["id"]

    await client.post(f"/deals/{deal_id}/nda/sign")
    identity["user"] = organisation
    nda_complete_resp = await client.post(f"/deals/{deal_id}/nda/sign")
    assert nda_complete_resp.status_code == 200
    assert nda_complete_resp.json()["nda_complete"] is True
    assert nda_complete_resp.json()["status"] == "negotiating"

    # 2. Document request / share after NDA
    # Seller cannot create a buyer doc request
    identity["user"] = innovator
    assert (
        await client.post(
            f"/deals/{deal_id}/document-requests",
            json={"description": "Seller should not request"},
        )
    ).status_code == 403

    # Buyer creates 2 requests: one to be declined, one to be approved
    identity["user"] = organisation
    req_decline = await client.post(
        f"/deals/{deal_id}/document-requests",
        json={"description": "Internal lab notebook", "requested_doc_type": "other"},
    )
    assert req_decline.status_code == 201, req_decline.text
    req_decline_id = req_decline.json()["id"]

    req_approve = await client.post(
        f"/deals/{deal_id}/document-requests",
        json={"description": "Signed IP Assignment Agreement draft", "requested_doc_type": "assignment"},
    )
    assert req_approve.status_code == 201, req_approve.text
    req_approve_id = req_approve.json()["id"]

    # Seller declines first request
    identity["user"] = innovator
    dec_resp = await client.patch(
        f"/deals/{deal_id}/document-requests/{req_decline_id}/respond",
        json={"action": "decline", "declined_reason": "Raw notebooks are out of scope"},
    )
    assert dec_resp.status_code == 200
    assert dec_resp.json()["status"] == "declined"

    # Seller uploads agreement doc after NDA and approves second request
    agreement_up = await client.post(
        "/documents/upload",
        data={"doc_type": "assignment", "deal_id": str(deal_id)},
        files={"file": ("ip-assignment.txt", b"IP Assignment Final Terms", "text/plain")},
    )
    assert agreement_up.status_code == 201, agreement_up.text
    agreement_id = agreement_up.json()["id"]

    # Cannot approve request using NDA itself
    bad_app = await client.patch(
        f"/deals/{deal_id}/document-requests/{req_approve_id}/respond",
        json={"action": "approve", "fulfilled_document_id": nda_id},
    )
    assert bad_app.status_code == 400

    app_resp = await client.patch(
        f"/deals/{deal_id}/document-requests/{req_approve_id}/respond",
        json={"action": "approve", "fulfilled_document_id": agreement_id},
    )
    assert app_resp.status_code == 200, app_resp.text
    assert app_resp.json()["status"] == "approved"
    assert app_resp.json()["fulfilled_document"]["id"] == agreement_id

    # Buyer downloads fulfilled document (triggers download audit log)
    identity["user"] = organisation
    dl_resp = await client.get(f"/deals/{deal_id}/documents/{agreement_id}/download")
    assert dl_resp.status_code == 200
    assert dl_resp.content == b"IP Assignment Final Terms"

    # 3. Admin-overseen e-sign flow
    # Non-admin cannot create e-sign
    assert (
        await client.post(
            f"/admin/deals/{deal_id}/esign-requests",
            json={"document_id": agreement_id},
        )
    ).status_code == 403

    identity["user"] = admin
    # Cannot create e-sign on NDA doc
    assert (
        await client.post(
            f"/admin/deals/{deal_id}/esign-requests",
            json={"document_id": nda_id},
        )
    ).status_code == 400

    # Admin creates e-sign -> PENDING_ADMIN; deal -> PENDING_SIGNATURE
    es_create = await client.post(
        f"/admin/deals/{deal_id}/esign-requests",
        json={"document_id": agreement_id, "admin_notes": "Admin witnessed final agreement."},
    )
    assert es_create.status_code == 201, es_create.text
    esign_id = es_create.json()["id"]
    assert es_create.json()["status"] == "pending_admin"
    queue = (await client.get("/admin/deals?status=pending_signature")).json()
    assert len(queue) == 1 and queue[0]["awaiting_admin"] == 1
    assert queue[0]["nda_complete"] and queue[0]["awaiting_parties"] == 0

    # Parties cannot sign while PENDING_ADMIN
    identity["user"] = organisation
    assert (await client.post(f"/esign-requests/{esign_id}/sign")).status_code == 409

    # Admin initiates -> PENDING_PARTIES
    identity["user"] = admin
    es_init = await client.post(f"/admin/esign-requests/{esign_id}/initiate", json={})
    assert es_init.status_code == 200
    assert es_init.json()["status"] == "pending_parties"
    queue = (await client.get("/admin/deals?status=pending_signature")).json()
    assert queue[0]["awaiting_parties"] == 1 and queue[0]["awaiting_admin"] == 0

    # Cannot complete deal before both parties sign
    assert (await client.post(f"/admin/deals/{deal_id}/complete")).status_code == 409

    # Buyer rejects briefly first, then signs; Seller signs -> COMPLETED & deal SIGNED
    identity["user"] = organisation
    es_rej = await client.post(
        f"/esign-requests/{esign_id}/reject",
        json={"reason": "Checking clause 4 first"},
    )
    assert es_rej.status_code == 200
    assert organisation.id in es_rej.json()["rejected_by"]

    es_buyer_sign = await client.post(f"/esign-requests/{esign_id}/sign")
    assert es_buyer_sign.status_code == 200
    assert es_buyer_sign.json()["status"] == "pending_parties"
    assert organisation.id in es_buyer_sign.json()["signed_by"]

    identity["user"] = innovator
    party_list = await client.get(f"/deals/{deal_id}/esign-requests")
    assert party_list.status_code == 200
    assert len(party_list.json()) == 1

    es_seller_sign = await client.post(f"/esign-requests/{esign_id}/sign")
    assert es_seller_sign.status_code == 200
    assert es_seller_sign.json()["status"] == "completed"
    assert {innovator.id, organisation.id}.issubset(set(es_seller_sign.json()["signed_by"]))

    deal_after_sign = await client.get(f"/deals/{deal_id}")
    assert deal_after_sign.json()["status"] == "signed"

    # 4. Deal completion -> mark patent SOLD & remove from search & cancel competing deal
    identity["user"] = admin
    complete_resp = await client.post(
        f"/admin/deals/{deal_id}/complete",
        json={"price_cents": 250000, "currency": "USD", "notes": "Settled and closed"},
    )
    assert complete_resp.status_code == 200, complete_resp.text
    assert complete_resp.json()["status"] == "completed"
    admin_inbox = (await client.get("/notifications")).json()["items"]
    assert {"nda_complete", "esign_rejected", "esign_signed", "deal_signed"} <= {
        item["event"] for item in admin_inbox
    }

    await db_session.refresh(patent)
    assert patent.status == PatentStatus.SOLD

    # Competing deal must be auto-cancelled
    competing_check = await client.get(f"/deals/{competing_deal_id}")
    assert competing_check.status_code == 200
    assert competing_check.json()["status"] == "cancelled"

    # Patent must be removed from browse, keyword fallback search, public detail, and new deal creation
    identity["user"] = organisation
    inbox = (await client.get("/notifications")).json()["items"]
    assert {"nda_uploaded", "document_shared", "document_approved", "document_declined",
            "esign_requested", "deal_signed", "deal_completed"} <= {item["event"] for item in inbox}
    assert all(item["path"] == f"/deals/{deal_id}" for item in inbox)
    mine = (await client.get("/deals/mine")).json()
    assert [deal["id"] for deal in mine] == [deal_id] and mine[0]["nda_complete"]
    browse_resp = await client.get("/patents")
    assert browse_resp.status_code == 200
    assert all(p["id"] != patent.id for p in browse_resp.json())

    search_resp = await client.post("/search/semantic", json={"query": "Listed test patent"})
    assert search_resp.status_code == 200
    assert all(item["patent"]["id"] != patent.id for item in search_resp.json())

    detail_resp = await client.get(f"/search/patents/{patent.id}")
    assert detail_resp.status_code == 404

    new_deal_resp = await client.post("/deals", json={"patent_id": patent.id})
    assert new_deal_resp.status_code == 404

    # 5. Audit trail covers every step
    deal_logs_resp = await client.get(f"/deals/{deal_id}/audit-logs")
    assert deal_logs_resp.status_code == 200, deal_logs_resp.text
    deal_events = {(row["resource_type"], row["action"]) for row in deal_logs_resp.json()}

    expected_events = {
        ("deal", "express_interest"),
        ("document", "upload"),
        ("deal", "sign_nda"),
        ("deal", "nda_complete"),
        ("document_request", "create"),
        ("document_request", "decline"),
        ("document_request", "approve"),
        ("document", "download"),
        ("esign_request", "create"),
        ("esign_request", "initiate"),
        ("esign_request", "reject"),
        ("esign_request", "sign"),
        ("deal", "deal_signed"),
        ("deal", "complete"),
        ("patent", "mark_sold"),
    }
    assert expected_events.issubset(deal_events), f"Missing audit events: {expected_events - deal_events}"

    # Non-admin blocked from global audit log
    assert (await client.get("/admin/audit-logs")).status_code == 403

    identity["user"] = admin
    admin_logs_resp = await client.get("/admin/audit-logs", params={"limit": 100})
    assert admin_logs_resp.status_code == 200
    assert len(admin_logs_resp.json()) >= len(expected_events)


@pytest.mark.asyncio
async def test_semantic_search_excludes_sold_patent_before_top_k_slice(
    deal_workflow_client, db_session: AsyncSession, monkeypatch
):
    """
    Verify semantic search excludes SOLD patents even when an embedding row still
    exists and has similarity score 1.0 (and does not consume a top_k=1 slot).
    """
    import json
    from app.patents.exchange_models import Embedding
    from app.search import router as search_router

    client, identity, innovator, organisation, patent, _ = deal_workflow_client

    second_patent = Patent(
        owner_id=innovator.id,
        title="Active listed photonics patent",
        description="Second patent that must still appear when top_k=1 and first is sold.",
        keywords="photonics",
        status=PatentStatus.LISTED,
    )
    db_session.add(second_patent)
    await db_session.commit()
    await db_session.refresh(second_patent)

    # patent (id 1) gets exact match [1, 0, ...], second_patent gets [0.6, 0.8, 0, ...]
    db_session.add_all(
        [
            Embedding(
                source_type="patent",
                source_id=patent.id,
                model_name="text-embedding-3-small",
                vector_json=json.dumps([1.0, 0.0] + [0.0] * 1534),
            ),
            Embedding(
                source_type="patent",
                source_id=second_patent.id,
                model_name="text-embedding-3-small",
                vector_json=json.dumps([0.6, 0.8] + [0.0] * 1534),
            ),
        ]
    )
    await db_session.commit()

    async def fake_embed(_query: str):
        return [1.0, 0.0] + [0.0] * 1534

    monkeypatch.setattr(search_router, "_embed_query", fake_embed)

    # Before sold: top_k=1 returns `patent`
    identity["user"] = organisation
    before = await client.post("/search/semantic", json={"query": "anything", "top_k": 1})
    assert before.status_code == 200
    assert before.json()[0]["patent"]["id"] == patent.id
    assert before.json()[0]["search_type"] == "semantic"

    # Mark first patent SOLD
    patent.status = PatentStatus.SOLD
    await db_session.commit()

    # After sold: top_k=1 MUST return `second_patent`, not empty!
    after = await client.post("/search/semantic", json={"query": "anything", "top_k": 1})
    assert after.status_code == 200
    assert len(after.json()) == 1
    assert after.json()[0]["patent"]["id"] == second_patent.id


