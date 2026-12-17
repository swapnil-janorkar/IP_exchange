"""
Hybrid search ranking utilities: multi-field BM25-style lexical relevance + recency + vector fusion.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.patents.models import Patent

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "with",
})

_FIELD_WEIGHTS = {
    "title": 3.0,
    "keywords": 2.5,
    "ai_summary": 1.5,
    "description": 1.0,
}


def tokenize_query(query: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+", query.lower())
    filtered = [t for t in raw if t not in _STOPWORDS]
    return filtered if filtered else raw


def lexical_relevance(patent: "Patent", query: str) -> float:
    """
    Compute calibrated [0.0, 1.0] lexical relevance across patent fields.

    Rewards:
      - Exact query substring in title / keywords
      - Weighted term coverage + saturated term frequency across fields
    """
    q_clean = query.strip().lower()
    terms = tokenize_query(q_clean)
    if not terms:
        return 0.0

    fields = {
        "title": (patent.title or "").lower(),
        "keywords": (patent.keywords or "").lower(),
        "ai_summary": (patent.ai_summary or "").lower(),
        "description": (patent.description or "").lower(),
    }

    max_possible = sum(_FIELD_WEIGHTS.values()) + 0.35
    total = 0.0
    for field_name, text in fields.items():
        if not text:
            continue
        weight = _FIELD_WEIGHTS[field_name]
        matched = 0
        tf_bonus = 0.0
        for term in terms:
            hits = text.count(term)
            if hits > 0:
                matched += 1
                tf_bonus += (1.0 - math.exp(-0.7 * hits))
        coverage = matched / len(terms)
        tf_norm = tf_bonus / len(terms)
        total += weight * (0.65 * coverage + 0.35 * tf_norm)

    if q_clean in fields["title"]:
        total += 0.25
    if q_clean in fields["keywords"]:
        total += 0.15

    return round(min(1.0, total / max_possible), 4)


def recency_boost(patent: "Patent") -> float:
    """Normalized recency score in [0.0, 1.0] with 90-day exponential decay."""
    created = getattr(patent, "created_at", None)
    if created is None:
        return 0.5
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (datetime.now(timezone.utc) - created).total_seconds() / 86400.0)
    return round(math.exp(-age_days / 90.0), 4)


def fuse_scores(
    semantic_sim: float,
    lex_score: float,
    recency: float,
) -> float:
    """Blend dense vector cosine similarity (65%), lexical match (30%), and recency (5%)."""
    blended = 0.65 * semantic_sim + 0.30 * lex_score + 0.05 * recency
    return round(min(1.0, max(0.0, blended)), 4)
