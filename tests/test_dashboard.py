from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.core.config import settings
from app.main import app
from app.notifications import email
from app.notifications.models import Notification
from app.notifications.service import notify_patent
from app.patents.models import Patent, PatentStatus

pytestmark = pytest.mark.asyncio


async def test_history_is_private_bounded_and_excludes_pagination(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", None)
    assert (await client.get("/search/history")).status_code == 403
    assert (await client.delete("/search/history")).status_code == 403
    buyer = User(email="first@example.com", role=UserRole.ORGANISATION, password_hash="unused")
    other = User(email="second@example.com", role=UserRole.ORGANISATION, password_hash="unused")
    patent = Patent(owner_id=1, title="Battery cell", description="A new cell design", status=PatentStatus.LISTED)
    db_session.add_all([buyer, other, patent])
    await db_session.commit()
    app.dependency_overrides[get_current_user] = lambda: buyer
    assert (await client.get("/patents/mine")).status_code == 403
    assert (await client.get("/admin/deals")).status_code == 403
    assert (await client.post("/search/keyword", json={"query": "  "})).status_code == 422
    for i in range(21):
        assert (await client.post("/search/keyword", json={"query": f"test {i}"})).status_code == 200
    assert len((await client.post("/search/semantic", json={"query": " Battery "})).json()) == 1
    await client.post("/search/keyword?offset=20", json={"query": "test 20"})
    items = (await client.get("/search/history")).json()
    assert len(items) == 20
    assert items[0]["query"] == "Battery" and items[0]["mode"] == "semantic"
    assert items[0]["result_count"] == 1
    assert items[1]["query"] == "test 20" and items[1]["result_count"] == 0
    assert items[-1]["query"] == "test 2"
    app.dependency_overrides[get_current_user] = lambda: other
    assert (await client.get("/search/history")).json() == []
    assert (await client.delete("/search/history")).status_code == 204
    app.dependency_overrides[get_current_user] = lambda: buyer
    assert (await client.get("/search/history")).json() == items
    assert (await client.delete("/search/history")).status_code == 204
    assert (await client.get("/search/history")).json() == []


async def test_verification_resubmission_inbox_and_proof(client, admin_user, tmp_path, monkeypatch):
    monkeypatch.setattr("app.patents.router._UPLOAD_DIR", tmp_path)
    original = app.dependency_overrides[get_current_user]
    patent = (await client.post("/patents", json={
        "title": "Power cell", "description": "An experimental power cell",
    })).json()
    path = f"/patents/{patent['id']}"
    upload = await client.post(path + "/upload-document", files={"file": ("proof.pdf", b"PDF", "application/pdf")})
    assert upload.status_code == 200
    doc = (await client.get(path + "/documents")).json()[0]
    assert (await client.post(path + "/submit", json={})).status_code == 200
    assert (await client.post(path + "/submit", json={})).status_code == 409
    assert (await client.get("/notifications")).json()["unread"] == 0
    app.dependency_overrides[get_current_user] = lambda: admin_user
    assert (await client.get(f"{path}/documents/{doc['id']}/download")).content == b"PDF"
    inbox = (await client.get("/notifications")).json()
    assert inbox["unread"] == 1 and inbox["items"][0]["event"] == "pending_verification"
    first = inbox["items"][0]["id"]
    response = await client.post(f"/verification/{patent['id']}/request-info", json={"message": "Explain the cell design"})
    assert response.status_code == 200
    app.dependency_overrides[get_current_user] = original
    assert (await client.patch(f"/notifications/{first}/read")).status_code == 404
    item = (await client.get("/notifications")).json()["items"][0]
    assert item["event"] == "additional_info_requested"
    assert "Explain" not in item["message"]
    for _ in range(2):
        assert (await client.patch(f"/notifications/{item['id']}/read")).status_code == 204
    assert (await client.get("/notifications")).json()["unread"] == 0
    assert (await client.patch(path, json={"description": "Updated cell description"})).status_code == 200
    assert (await client.post(path + "/submit", json={})).status_code == 200
    app.dependency_overrides[get_current_user] = lambda: admin_user
    assert (await client.patch(f"/notifications/read-all?through={first}")).status_code == 204
    assert (await client.get("/notifications")).json()["unread"] == 1


async def test_outbox_rollback_retry_and_delivery(db_session, admin_user, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    monkeypatch.setattr(settings, "smtp_starttls", True)
    monkeypatch.setattr(settings, "smtp_username", None)
    smtp = MagicMock()
    monkeypatch.setattr(email.smtplib, "SMTP", smtp)
    server = smtp.return_value.__enter__.return_value
    server.send_message.side_effect = [OSError("offline"), None]
    patent = Patent(id=7, status=PatentStatus.PENDING_VERIFICATION)
    await notify_patent(db_session, patent)
    await db_session.rollback()
    assert not await deliver(db_session)
    await notify_patent(db_session, patent)
    await db_session.commit()
    assert await deliver(db_session)
    item = await db_session.scalar(select(Notification))
    assert item.email_attempts == 1 and item.email_due_at and not item.email_sent_at
    assert not await deliver(db_session)
    item.email_due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db_session.commit()
    assert await deliver(db_session)
    await db_session.refresh(item)
    assert item.email_attempts == 2 and item.email_sent_at and not item.email_due_at
    assert not await deliver(db_session)
    assert server.starttls.call_count == 2
    mail = server.send_message.call_args.args[0]
    assert str(mail["To"]) == "admin@example.com"
    assert "Patent #7" in mail.get_content()


async def deliver(db):
    result = await email.deliver_next(db)
    await db.commit()
    return result


async def test_public_registration_cannot_join_admin_queue(unauthenticated_client):
    response = await unauthenticated_client.post("/auth/register", json={
        "email": "public@example.com", "password": "Example123!", "role": "admin",
    })
    assert response.status_code == 422
    assert (await unauthenticated_client.get("/notifications")).status_code in (401, 403)
