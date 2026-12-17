from datetime import datetime, timedelta, timezone
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import (
    LOCAL_EMBEDDING_MODEL,
    _local_summary,
    compute_local_embedding,
    generate_and_store_embedding,
    generate_patent_summary,
    reset_ai_circuit_breaker,
)
from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.refresh_token_models import RefreshToken
from app.auth.security import create_doc_access_token, hash_password
from app.core.audit_models import AuditLog
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.documents import storage
from app.main import app
from app.patents.exchange_models import Document, DocumentType
from app.patents.models import Patent, PatentStatus
from app.search.ranking import lexical_relevance
from app.search.vector_index import vector_index


@pytest.fixture(autouse=True)
def _reset_singletons():
    vector_index.invalidate()
    vector_index.invalidate_queries()
    rate_limiter.reset()
    reset_ai_circuit_breaker()
    yield
    vector_index.invalidate()
    vector_index.invalidate_queries()
    rate_limiter.reset()
    reset_ai_circuit_breaker()


@pytest.mark.asyncio
async def test_extractive_summary_and_local_hybrid_embedding_vector_search(
    db_session: AsyncSession, monkeypatch, unauthenticated_client: AsyncClient
):
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "anthropic_api_key", None)

    owner = User(
        email="ai-owner@example.com",
        password_hash=hash_password("Secret123!"),
        role=UserRole.INNOVATOR,
        is_active=True,
        is_verified=True,
    )
    buyer = User(
        email="ai-buyer@example.com",
        password_hash=hash_password("Secret123!"),
        role=UserRole.ORGANISATION,
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([owner, buyer])
    await db_session.commit()
    await db_session.refresh(owner)
    await db_session.refresh(buyer)

    p1 = Patent(
        owner_id=owner.id,
        title="Solid-state lithium ceramic electrolyte",
        description=(
            "A dense garnet-type solid electrolyte suppresses dendrite propagation in high-energy cells. "
            "Sintering with alumina dopants lowers interfacial impedance below 15 ohm-cm2 at room temperature. "
            "This patent also references auxiliary packaging clamps."
        ),
        keywords="solid-state battery, electrolyte, dendrite, energy storage",
        status=PatentStatus.LISTED,
    )
    p2 = Patent(
        owner_id=owner.id,
        title="Automated greenhouse irrigation valve",
        description="A mechanical drip valve actuated by soil moisture tension for agricultural beds.",
        keywords="irrigation, agriculture, soil valve",
        status=PatentStatus.LISTED,
    )
    db_session.add_all([p1, p2])
    await db_session.commit()
    await db_session.refresh(p1)
    await db_session.refresh(p2)

    summary = await generate_patent_summary(p1, db_session)
    assert summary is not None
    assert "licensing and acquisition potential" not in summary.lower()
    assert "electrolyte" in summary.lower()

    real1 = await generate_and_store_embedding(p1, db_session)
    real2 = await generate_and_store_embedding(p2, db_session)
    assert real1 is False and real2 is False  # local-hybrid used without API key

    # Semantic search via normalized NumPy index must rank p1 cleanly above p2
    login = await unauthenticated_client.post(
        "/auth/login",
        json={"email": "ai-buyer@example.com", "password": "Secret123!"},
    )
    token = login.json()["access_token"]
    search_resp = await unauthenticated_client.post(
        "/search/semantic",
        headers={"Authorization": f"Bearer {token}"},
        json={"query": "dendrite solid electrolyte battery storage", "top_k": 2},
    )
    assert search_resp.status_code == 200, search_resp.text
    results = search_resp.json()
    assert len(results) >= 1
    assert results[0]["patent"]["id"] == p1.id
    assert results[0]["search_type"] == "semantic"
    assert results[0]["score_breakdown"]["semantic"] > 0

    # Verify lexical relevance prefers multi-field match
    assert lexical_relevance(p1, "solid electrolyte battery") > lexical_relevance(p2, "solid electrolyte battery")
    vec = compute_local_embedding("solid electrolyte", title="solid electrolyte", keywords="battery")
    assert len(vec) == 1536
    assert any(abs(v) > 0 for v in vec)
    assert LOCAL_EMBEDDING_MODEL == "local-hybrid-1536"


@pytest.mark.asyncio
async def test_jwt_refresh_reuse_detection_sessions_and_rate_limiting(
    db_session: AsyncSession, unauthenticated_client: AsyncClient, monkeypatch
):
    user = User(
        email="sec-user@example.com",
        password_hash=hash_password("StrongPass123!"),
        role=UserRole.INNOVATOR,
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    # Doc access token must NEVER authenticate regular API routes
    doc_tok, _ = create_doc_access_token(document_id=1, deal_id=1, user_id=user.id, expires_minutes=10)
    bad_me = await unauthenticated_client.get("/auth/me", headers={"Authorization": f"Bearer {doc_tok}"})
    assert bad_me.status_code == 401

    login = await unauthenticated_client.post(
        "/auth/login",
        json={"email": "sec-user@example.com", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    rt1 = login.json()["refresh_token"]
    at1 = login.json()["access_token"]

    # Active session visible
    sess_resp = await unauthenticated_client.get("/auth/sessions", headers={"Authorization": f"Bearer {at1}"})
    assert sess_resp.status_code == 200
    assert len(sess_resp.json()) == 1

    # Rotate refresh token once -> rt1 revoked, rt2 active
    rot = await unauthenticated_client.post("/auth/refresh", json={"refresh_token": rt1})
    assert rot.status_code == 200
    rt2 = rot.json()["refresh_token"]

    # Replay revoked rt1 -> 401 AND revokes rt2 immediately!
    replay = await unauthenticated_client.post("/auth/refresh", json={"refresh_token": rt1})
    assert replay.status_code == 401

    after_replay = await unauthenticated_client.post("/auth/refresh", json={"refresh_token": rt2})
    assert after_replay.status_code == 401

    reuse_log = await db_session.scalar(
        select(AuditLog).where(AuditLog.actor_id == user.id, AuditLog.action == "refresh_reuse_detected")
    )
    assert reuse_log is not None and reuse_log.outcome == "failure"

    # Login again & test logout-all
    login2 = await unauthenticated_client.post(
        "/auth/login",
        json={"email": "sec-user@example.com", "password": "StrongPass123!"},
    )
    at2 = login2.json()["access_token"]
    rt3 = login2.json()["refresh_token"]
    out_all = await unauthenticated_client.post("/auth/logout-all", headers={"Authorization": f"Bearer {at2}"})
    assert out_all.status_code == 200 and out_all.json()["revoked_sessions"] >= 1
    assert (await unauthenticated_client.post("/auth/refresh", json={"refresh_token": rt3})).status_code == 401

    # Rate limit triggers 429 after configured threshold
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 2)
    rate_limiter.reset()
    for _ in range(2):
        r = await unauthenticated_client.post("/auth/login", json={"email": "sec-user@example.com", "password": "WrongPass123!"})
        assert r.status_code == 401
    blocked = await unauthenticated_client.post("/auth/login", json={"email": "sec-user@example.com", "password": "WrongPass123!"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


@pytest.mark.asyncio
async def test_document_access_expiry_timed_share_links_and_soft_delete_recovery(
    db_session: AsyncSession, tmp_path, monkeypatch
):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(storage, "UPLOAD_DIR", upload_dir)
    patent_dir = tmp_path / "patents"
    patent_dir.mkdir()
    monkeypatch.setattr("app.patents.router._UPLOAD_DIR", patent_dir)

    seller = User(email="sd-seller@example.com", password_hash="x", role=UserRole.INNOVATOR, is_active=True, is_verified=True)
    buyer = User(email="sd-buyer@example.com", password_hash="x", role=UserRole.ORGANISATION, is_active=True, is_verified=True)
    admin = User(email="sd-admin@example.com", password_hash="x", role=UserRole.ADMIN, is_active=True, is_verified=True)
    db_session.add_all([seller, buyer, admin])
    await db_session.commit()
    for u in (seller, buyer, admin):
        await db_session.refresh(u)

    identity = {"user": seller}
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: identity["user"]

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # Soft delete & restore patent + proof document
            p_resp = await c.post(
                "/patents",
                json={"title": "Recoverable patent", "description": "Detailed description for recovery testing."},
            )
            assert p_resp.status_code == 201
            pid = p_resp.json()["id"]
            up_proof = await c.post(
                f"/patents/{pid}/upload-document",
                files={"file": ("proof.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
            )
            assert up_proof.status_code == 200
            proof_id = (await c.get(f"/patents/{pid}/documents")).json()[0]["id"]

            assert (await c.delete(f"/patents/{pid}/documents/{proof_id}")).status_code == 204
            assert (await c.get(f"/patents/{pid}/documents")).json() == []
            assert len((await c.get(f"/patents/{pid}/documents/trash")).json()) == 1
            assert (await c.post(f"/patents/{pid}/documents/{proof_id}/restore")).status_code == 200
            assert len((await c.get(f"/patents/{pid}/documents")).json()) == 1

            assert (await c.delete(f"/patents/{pid}")).status_code == 204
            assert (await c.get(f"/patents/{pid}")).status_code == 404
            assert len((await c.get("/patents/trash")).json()) == 1
            assert (await c.post(f"/patents/{pid}/restore")).status_code == 200
            assert (await c.get(f"/patents/{pid}")).status_code == 200

            # List patent -> create deal -> complete NDA -> test document expiry & timed share link + deal doc soft-delete
            p_obj = await db_session.get(Patent, pid)
            p_obj.status = PatentStatus.LISTED
            await db_session.commit()

            identity["user"] = buyer
            deal_id = (await c.post("/deals", json={"patent_id": pid})).json()["id"]

            identity["user"] = seller
            await c.post(
                "/documents/upload",
                data={"doc_type": "nda", "deal_id": str(deal_id)},
                files={"file": ("nda.txt", b"NDA", "text/plain")},
            )
            await c.post(f"/deals/{deal_id}/nda/sign")
            identity["user"] = buyer
            await c.post(f"/deals/{deal_id}/nda/sign")

            identity["user"] = seller
            shared = await c.post(
                "/documents/upload",
                data={"doc_type": "assignment", "deal_id": str(deal_id), "expires_in_hours": "24"},
                files={"file": ("assign.txt", b"Assignment Secret", "text/plain")},
            )
            assert shared.status_code == 201, shared.text
            doc_id = shared.json()["id"]

            # Generate timed share link while active
            link_resp = await c.post(f"/deals/{deal_id}/documents/{doc_id}/share-link?expires_in_minutes=15")
            assert link_resp.status_code == 200
            share_url = link_resp.json()["share_url"]
            assert (await c.get(share_url)).content == b"Assignment Secret"

            # Force document expiration -> both direct download and timed link return 410 Gone
            doc_row = await db_session.get(Document, doc_id)
            doc_row.access_expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            await db_session.commit()

            identity["user"] = buyer
            assert (await c.get(f"/deals/{deal_id}/documents/{doc_id}/download")).status_code == 410
            assert (await c.get(share_url)).status_code == 410

            # Seller clears expiry -> downloadable again
            identity["user"] = seller
            assert (
                await c.patch(f"/deals/{deal_id}/documents/{doc_id}/access", json={"expires_in_hours": None})
            ).status_code == 200
            identity["user"] = buyer
            assert (await c.get(f"/deals/{deal_id}/documents/{doc_id}/download")).status_code == 200

            # Soft-delete & restore deal document
            identity["user"] = seller
            assert (await c.delete(f"/deals/{deal_id}/documents/{doc_id}")).status_code == 204
            assert len((await c.get(f"/deals/{deal_id}/documents/trash")).json()) == 1
            assert (await c.post(f"/deals/{deal_id}/documents/{doc_id}/restore")).status_code == 200

            # Analytics prompts & cross-cutting activity logs + CSV export
            ov = await c.get("/analytics/overview")
            assert ov.status_code == 200 and ov.json()["role"] == "innovator"
            ask = await c.post("/analytics/ask", json={"prompt": "Summarize bottlenecks in deals and NDAs"})
            assert ask.status_code == 200
            assert ask.json()["engine"] == "local_analyst"
            assert len(ask.json()["highlights"]) >= 1

            my_act = await c.get("/activity/mine")
            assert my_act.status_code == 200 and len(my_act.json()) >= 3

            identity["user"] = admin
            export_resp = await c.get("/admin/audit-logs/export")
            assert export_resp.status_code == 200
            assert "text/csv" in export_resp.headers["content-type"]
            assert "restore" in export_resp.text
    finally:
        app.dependency_overrides.clear()
