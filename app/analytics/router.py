"""Analytics overview & natural-language analytics prompt endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.service import answer_analytics_prompt, build_analytics_overview
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.core.audit_service import record_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit

router = APIRouter(prefix="/analytics", tags=["analytics"])


class AnalyticsAskRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    prompt: str = Field(..., min_length=3, max_length=500)


@router.get("/overview")
async def analytics_overview(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return live role-scoped marketplace/portfolio telemetry and suggested prompts."""
    return await build_analytics_overview(db, user)


@router.post(
    "/ask",
    dependencies=[Depends(rate_limit("analytics_ask", lambda: settings.rate_limit_ai_per_minute, 60))],
)
async def ask_analytics(
    body: AnalyticsAskRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Run an AI-assisted or deterministic analytical prompt grounded on live DB state."""
    result = await answer_analytics_prompt(db, user, body.prompt)
    record_audit_log(
        db,
        actor_id=user.id,
        resource_type="analytics",
        resource_id=None,
        action="ask_prompt",
        detail=f"Ran analytics prompt via {result['engine']}: '{body.prompt[:120]}'",
        request=request,
    )
    await db.commit()
    return result
