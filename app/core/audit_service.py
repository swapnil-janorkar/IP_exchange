"""Shared audit trail helpers so every module logs actions uniformly."""

from __future__ import annotations

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_models import AuditLog


def record_audit_log(
    db: AsyncSession,
    *,
    actor_id: int | None,
    resource_type: str,
    resource_id: int | None,
    action: str,
    outcome: str = "success",
    detail: str | None = None,
    request: Request | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuditLog:
    """Append an AuditLog row to the current transaction."""
    resolved_ip = ip_address if ip_address is not None else (
        request.client.host if request and request.client else None
    )
    resolved_ua = user_agent if user_agent is not None else (
        request.headers.get("user-agent") if request else None
    )
    entry = AuditLog(
        actor_id=actor_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        outcome=outcome,
        detail=detail,
        ip_address=resolved_ip,
        user_agent=resolved_ua,
    )
    db.add(entry)
    return entry
