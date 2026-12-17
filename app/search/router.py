"""
Semantic & hybrid search router.

POST /search/semantic
  - Embeds query via OpenAI `text-embedding-3-small` (with TTL query cache + quota breaker)
    or deterministic `local-hybrid-1536` vector embedder
  - Scores LISTED, non-deleted patents in <1ms using normalized NumPy matrix `M @ q`
  - Blends vector similarity (65%) + multi-field BM25-style lexical match (30%) + recency (5%)
  - Merges lexical fallback hits so freshly listed un-indexed patents remain discoverable

POST /search/keyword
  - Multi-term tokenized search ranked by lexical relevance + recency
"""

from __future__ import annotations

from datetime import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import (
    LOCAL_EMBEDDING_MODEL,
    compute_local_embedding,
    is_openai_available,
    mark_openai_unavailable,
)
from app.auth.dependencies import get_current_user
from app.auth.models import User, UserRole
from app.auth.rbac import require_role
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.patents.models import Patent, PatentStatus
from app.patents.router import search_listed
from app.patents.schemas import PatentPublicOut
from app.search.models import SearchHistory
from app.search.ranking import fuse_scores, lexical_relevance, recency_boost
from app.search.vector_index import vector_index

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["search"])


class SemanticSearchRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    query: str = Field(..., min_length=2, max_length=500, description="Natural-language search query")
    top_k: int = Field(default=10, ge=1, le=50, description="Number of results to return")


class SemanticResult(BaseModel):
    patent: PatentPublicOut
    score: float = Field(..., description="Hybrid relevance score (0–1)")
    search_type: str = Field(..., description="'semantic' | 'keyword_fallback'")
    score_breakdown: dict[str, float] | None = None


async def _embed_query(query: str) -> list[float] | None:
    """Embed a query string with OpenAI (cached). Returns None if unavailable."""
    if not is_openai_available():
        return None
    cached = vector_index.get_cached_query("text-embedding-3-small", query)
    if cached is not None:
        return cached
    try:
        import openai  # type: ignore
        client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
        response = await client.embeddings.create(
            model="text-embedding-3-small",
            input=query,
        )
        vec = response.data[0].embedding
        vector_index.set_cached_query("text-embedding-3-small", query, vec)
        return vec
    except Exception as exc:
        mark_openai_unavailable(exc)
        logger.warning("Could not embed search query via OpenAI, using local hybrid fallback")
        return None


def _get_local_query_vector(query: str) -> list[float]:
    cached = vector_index.get_cached_query(LOCAL_EMBEDDING_MODEL, query)
    if cached is not None:
        return cached
    vec = compute_local_embedding(query, title=query, keywords=query)
    vector_index.set_cached_query(LOCAL_EMBEDDING_MODEL, query, vec)
    return vec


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
    return list(
        await db.scalars(
            select(SearchHistory)
            .where(SearchHistory.owner_id == user.id)
            .order_by(SearchHistory.id.desc())
            .limit(20)
        )
    )


@router.delete("/history", status_code=204)
async def clear_history(user: User = Depends(organisation), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(SearchHistory).where(SearchHistory.owner_id == user.id))
    await db.commit()


async def _remember(db: AsyncSession, owner: int, query: str, mode: str, count: int):
    db.add(SearchHistory(owner_id=owner, query=query, mode=mode, result_count=count))
    await db.flush()
    recent = (
        select(SearchHistory.id)
        .where(SearchHistory.owner_id == owner)
        .order_by(SearchHistory.id.desc())
        .limit(20)
    )
    await db.execute(
        delete(SearchHistory)
        .where(SearchHistory.owner_id == owner, SearchHistory.id.not_in(recent))
        .execution_options(synchronize_session=False)
    )
    await db.commit()


@router.post(
    "/keyword",
    response_model=list[PatentPublicOut],
    dependencies=[Depends(rate_limit("search_keyword", lambda: settings.rate_limit_search_per_minute, 60))],
)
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


@router.post(
    "/semantic",
    response_model=list[SemanticResult],
    dependencies=[Depends(rate_limit("search_semantic", lambda: settings.rate_limit_search_per_minute, 60))],
)
async def semantic_search(
    body: SemanticSearchRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SemanticResult]:
    """
    Hybrid semantic + lexical patent search over normalized NumPy vector partitions.
    Only LISTED, non-deleted patents are returned.
    """
    results = await _semantic_results(body, db)
    if user.role == UserRole.ORGANISATION:
        await _remember(db, user.id, body.query, "semantic", len(results))
    return results


async def _semantic_results(body: SemanticSearchRequest, db: AsyncSession) -> list[SemanticResult]:
    await vector_index.ensure_loaded(db)
    models = vector_index.available_models()

    query_vector = await _embed_query(body.query)
    active_model: str | None = None
    active_vec: list[float] | None = None

    if query_vector is not None and "text-embedding-3-small" in models:
        active_model = "text-embedding-3-small"
        active_vec = query_vector
    elif LOCAL_EMBEDDING_MODEL in models:
        active_model = LOCAL_EMBEDDING_MODEL
        active_vec = _get_local_query_vector(body.query)

    if active_model is not None and active_vec is not None:
        # Retrieve extra vector candidates before hybrid lexical+recency re-ranking.
        candidate_k = min(max(body.top_k * 3, 25), 150)
        vec_hits = vector_index.search(active_vec, active_model, top_k=candidate_k)

        scored_by_id: dict[int, tuple[Patent, float, dict[str, float]]] = {}
        for patent, sim in vec_hits:
            lex = lexical_relevance(patent, body.query)
            rec = recency_boost(patent)
            final = fuse_scores(sim, lex, rec)
            scored_by_id[patent.id] = (
                patent,
                final,
                {"semantic": round(sim, 4), "lexical": lex, "recency": rec},
            )

        # Merge direct lexical matches in case a newly listed patent has not yet been embedded.
        lex_hits = await search_listed(db, body.query, body.top_k, 0)
        for patent in lex_hits:
            if patent.id not in scored_by_id:
                lex = lexical_relevance(patent, body.query)
                rec = recency_boost(patent)
                final = fuse_scores(0.0, lex, rec)
                scored_by_id[patent.id] = (
                    patent,
                    final,
                    {"semantic": 0.0, "lexical": lex, "recency": rec},
                )

        ranked = sorted(scored_by_id.values(), key=lambda x: x[1], reverse=True)[: body.top_k]
        return [
            SemanticResult(
                patent=PatentPublicOut.model_validate(patent),
                score=final,
                search_type="semantic",
                score_breakdown=breakdown,
            )
            for patent, final, breakdown in ranked
        ]

    return await _keyword_fallback(body.query, body.top_k, db)


async def _keyword_fallback(query: str, top_k: int, db: AsyncSession) -> list[SemanticResult]:
    """Ranked multi-term lexical fallback when no embeddings exist."""
    patents = await search_listed(db, query, top_k, 0)
    results: list[SemanticResult] = []
    for p in patents:
        lex = lexical_relevance(p, query)
        rec = recency_boost(p)
        score = round(min(1.0, 0.90 * lex + 0.10 * rec), 4) if lex > 0 else 1.0
        results.append(
            SemanticResult(
                patent=PatentPublicOut.model_validate(p),
                score=score,
                search_type="keyword_fallback",
                score_breakdown={"semantic": 0.0, "lexical": lex, "recency": rec},
            )
        )
    return results


@router.get("/patents/{patent_id}", response_model=PatentPublicOut)
async def get_public_patent(
    patent_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Patent:
    """Fetch a single active LISTED patent by ID for the detail page."""
    patent = await db.get(Patent, patent_id)
    if patent is None or patent.deleted_at is not None or patent.status != PatentStatus.LISTED:
        raise HTTPException(404, "Patent not found or not listed")
    return patent
