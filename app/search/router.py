"""
Semantic search router.

POST /search/semantic
  - Embeds the query with OpenAI text-embedding-3-small
  - Loads all patent embeddings from the DB (stored as JSON vectors)
  - Computes cosine similarity in Python (pgvector-equivalent logic)
  - Returns top-k LISTED patents sorted by similarity score

Falls back gracefully to keyword search if OpenAI is not configured.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.rbac import require_role
from app.patents.router import search_listed
from app.search.models import SearchHistory
from app.core.config import settings
from app.core.database import get_db
from app.patents.exchange_models import Embedding
from app.patents.models import Patent, PatentStatus
from app.patents.schemas import PatentPublicOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["search"])


# ─── Schemas ──────────────────────────────────────────────────────────────────


class SemanticSearchRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    query: str = Field(..., min_length=2, max_length=500, description="Natural-language search query")
    top_k: int = Field(default=10, ge=1, le=50, description="Number of results to return")


class SemanticResult(BaseModel):
    patent: PatentPublicOut
    score: float = Field(..., description="Cosine similarity score (0–1)")
    search_type: str = Field(..., description="'semantic' | 'keyword_fallback'")


# ─── Cosine similarity (pure Python — pgvector equivalent) ────────────────────


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _embed_query(query: str) -> list[float] | None:
    """Embed a query string with OpenAI. Returns None if not configured."""
    if not settings.openai_api_key:
        return None
    try:
        import openai  # type: ignore
        client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
        response = await client.embeddings.create(
            model="text-embedding-3-small",
            input=query,
        )
        return response.data[0].embedding
    except Exception:
        logger.warning("Could not embed search query, using keyword fallback")
        return None


# ─── Endpoint ─────────────────────────────────────────────────────────────────


class HistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    query: str
    mode: str
    result_count: int
    created_at: datetime


organisation = require_role(UserRole.ORGANISATION)


@router.get("/history", response_model=list[HistoryItem])
async def history(user: User = Depends(organisation), db: AsyncSession = Depends(get_db)):
    return list(await db.scalars(
        select(SearchHistory).where(SearchHistory.owner_id == user.id)
        .order_by(SearchHistory.id.desc()).limit(20)
    ))


@router.delete("/history", status_code=204)
async def clear_history(user: User = Depends(organisation), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(SearchHistory).where(SearchHistory.owner_id == user.id))
    await db.commit()


async def _remember(db: AsyncSession, owner: int, query: str, mode: str, count: int):
    db.add(SearchHistory(owner_id=owner, query=query, mode=mode, result_count=count))
    await db.flush()
    recent = (select(SearchHistory.id).where(SearchHistory.owner_id == owner)
              .order_by(SearchHistory.id.desc()).limit(20))
    await db.execute(delete(SearchHistory).where(
        SearchHistory.owner_id == owner, SearchHistory.id.not_in(recent)
    ).execution_options(synchronize_session=False))
    await db.commit()


@router.post("/keyword", response_model=list[PatentPublicOut])
async def keyword_search(
    body: SemanticSearchRequest,
    offset: int = Query(default=0, ge=0),
    user: User = Depends(organisation),
    db: AsyncSession = Depends(get_db),
):
    results = await search_listed(db, body.query, body.top_k, offset)
    if offset == 0:
        await _remember(db, user.id, body.query, "keyword", len(results))
    return results


@router.post("/semantic", response_model=list[SemanticResult])
async def semantic_search(
    body: SemanticSearchRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SemanticResult]:
    """
    Semantic patent search using cosine similarity over OpenAI embeddings.

    If the OpenAI API key is not configured, falls back to SQL ILIKE keyword
    search and sets search_type='keyword_fallback' on each result.

    Only LISTED patents are returned.
    """

    results = await _semantic_results(body, db)
    if user.role == UserRole.ORGANISATION:
        await _remember(db, user.id, body.query, "semantic", len(results))
    return results


async def _semantic_results(body: SemanticSearchRequest, db: AsyncSession) -> list[SemanticResult]:
    # 1. Try to embed the query
    query_vector = await _embed_query(body.query)

    # ── Semantic path ──────────────────────────────────────────────────────
    if query_vector is not None:
        # Load embeddings joined to LISTED patents only so SOLD/inactive patents
        # are excluded before top-k slicing.
        emb_result = await db.execute(
            select(Embedding, Patent)
            .join(Patent, Embedding.source_id == Patent.id)
            .where(
                Embedding.source_type == "patent",
                Embedding.model_name != "placeholder-zero-1536",
                Patent.status == PatentStatus.LISTED,
            )
        )
        rows = list(emb_result.all())

        if not rows:
            logger.info("No real embeddings found for listed patents — falling back to keyword search")
            return await _keyword_fallback(body.query, body.top_k, db)

        # Score each listed patent embedding
        scored: list[tuple[Patent, float]] = []
        for emb, patent in rows:
            try:
                vec: list[float] = json.loads(emb.vector_json)
                score = _cosine_similarity(query_vector, vec)
                scored.append((patent, score))
            except Exception:
                continue

        scored.sort(key=lambda x: x[1], reverse=True)
        return [
            SemanticResult(
                patent=PatentPublicOut.model_validate(patent),
                score=round(score, 4),
                search_type="semantic",
            )
            for patent, score in scored[: body.top_k]
        ]

    # ── Keyword fallback ───────────────────────────────────────────────────
    return await _keyword_fallback(body.query, body.top_k, db)


async def _keyword_fallback(query: str, top_k: int, db: AsyncSession) -> list[SemanticResult]:
    """ILIKE keyword search when embeddings are unavailable."""
    patents = await search_listed(db, query, top_k, 0)
    return [
        SemanticResult(
            patent=PatentPublicOut.model_validate(p),
            score=1.0,
            search_type="keyword_fallback",
        )
        for p in patents
    ]


# ─── Public detail endpoint ────────────────────────────────────────────────────


@router.get("/patents/{patent_id}", response_model=PatentPublicOut)
async def get_public_patent(
    patent_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Patent:
    """
    Fetch a single LISTED patent by ID for the detail page.
    Returns full public fields including ai_summary.
    """
    patent = await db.get(Patent, patent_id)
    if patent is None or patent.status != PatentStatus.LISTED:
        from fastapi import HTTPException
        raise HTTPException(404, "Patent not found or not listed")
    return patent
