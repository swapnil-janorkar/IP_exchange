"""
AI service — Patent summarization, quota-resilient LLM access, and hybrid dense embeddings.

On patent approval / regeneration:
  1. generate_patent_summary()      -> produces crisp technical summary (LLM + extractive NLP fallback)
  2. generate_and_store_embedding() -> stores 1536-dim OpenAI or local-hybrid vector and updates index
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
import logging
import math
import re
import time
from typing import TYPE_CHECKING

import numpy as np
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.search.vector_index import vector_index

if TYPE_CHECKING:
    from app.patents.models import Patent

logger = logging.getLogger(__name__)

LOCAL_EMBEDDING_MODEL = "local-hybrid-1536"
EMBEDDING_DIM = 1536

# Circuit breaker for OpenAI / Anthropic quota errors so failed calls don't stall every request.
_openai_cooldown_until: float = 0.0
_last_openai_key: str | None = None

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from",
    "has", "have", "in", "into", "is", "it", "its", "of", "on", "or", "that",
    "the", "their", "there", "these", "this", "to", "using", "via", "was",
    "which", "with", "within", "method", "system", "device", "apparatus",
})


def is_openai_available() -> bool:
    """True when an OpenAI API key is set and not in quota/auth cooldown."""
    global _openai_cooldown_until, _last_openai_key
    if not settings.openai_api_key:
        return False
    if settings.openai_api_key != _last_openai_key:
        _last_openai_key = settings.openai_api_key
        _openai_cooldown_until = 0.0
    return time.monotonic() >= _openai_cooldown_until


def mark_openai_unavailable(exc: Exception) -> None:
    """Trip short circuit-breaker when quota or auth permanently rejects requests."""
    global _openai_cooldown_until
    msg = str(exc).lower()
    if any(code in msg for code in ("insufficient_quota", "credit_balance_exhausted", "invalid_api_key", "401", "429")):
        _openai_cooldown_until = time.monotonic() + 600.0  # 10 min cooldown


def reset_ai_circuit_breaker() -> None:
    """Test helper to clear quota cooldown."""
    global _openai_cooldown_until
    _openai_cooldown_until = 0.0


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]{2,}", text.lower()) if t not in _STOPWORDS]


def _local_summary(patent: "Patent") -> str:
    """
    Extractive NLP patent summarizer (zero external API required).

    Scores sentences by normalized term salience (TF * IDF proxy), overlap with
    title and domain keywords, and narrative position, returning a concise 2-3
    sentence technical summary without template fluff.
    """
    title = re.sub(r"\s+", " ", patent.title or "").strip()
    description = re.sub(r"\s+", " ", patent.description or "").strip()
    keywords = [k.strip() for k in (patent.keywords or "").split(",") if k.strip()]

    title_terms = set(_tokenize(title))
    kw_terms = set(_tokenize(" ".join(keywords)))

    raw_sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", description)
        if len(s.strip()) >= 12
    ]

    if not raw_sentences:
        core = description[:260].rstrip(" ,;:") if description else f"{title} technical disclosure."
        if core and not core.endswith((".", "!", "?")):
            core += "."
        if keywords:
            return f"{core} Key domains: {', '.join(keywords[:5])}."
        return core

    if len(raw_sentences) <= 2:
        selected = raw_sentences
    else:
        doc_tokens = _tokenize(description)
        tf = Counter(doc_tokens)
        total_tokens = max(len(doc_tokens), 1)

        scored: list[tuple[int, float, str]] = []
        for idx, sent in enumerate(raw_sentences):
            tokens = _tokenize(sent)
            if not tokens:
                continue
            unique_tokens = set(tokens)
            # Token salience + boost for title & keyword alignment + lead position bonus
            salience = sum(tf[t] / total_tokens for t in unique_tokens) / math.sqrt(len(tokens))
            title_overlap = len(unique_tokens & title_terms) / max(len(title_terms), 1)
            kw_overlap = len(unique_tokens & kw_terms) / max(len(kw_terms), 1)
            pos_bonus = 0.35 if idx == 0 else (0.18 if idx == 1 else 0.0)
            length_penalty = -0.25 if len(tokens) < 5 else 0.0
            score = salience + 0.45 * title_overlap + 0.35 * kw_overlap + pos_bonus + length_penalty
            scored.append((idx, score, sent))

        scored.sort(key=lambda item: item[1], reverse=True)
        chosen: list[tuple[int, str]] = []
        char_budget = 0
        for idx, _score, sent in scored:
            if len(chosen) >= 3 or (len(chosen) >= 2 and char_budget + len(sent) > 420):
                break
            chosen.append((idx, sent))
            char_budget += len(sent)
        chosen.sort(key=lambda item: item[0])
        selected = [s for _, s in chosen]

    summary = " ".join(s if s.endswith((".", "!", "?")) else f"{s}." for s in selected)
    # Prepend crisp framing if summary does not already reference the title domain
    if title and title.lower() not in summary.lower() and len(summary) < 360:
        summary = f"{title}: {summary}"
    if keywords:
        kw_suffix = f" Key domains: {', '.join(keywords[:5])}."
        if len(summary) + len(kw_suffix) <= 520:
            summary = f"{summary}{kw_suffix}"
    return summary.strip()


def _hash_feature(feature: str, dim: int = EMBEDDING_DIM) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest, "little")
    bucket = val % dim
    sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
    return bucket, sign


def compute_local_embedding(text: str, *, title: str = "", keywords: str = "") -> list[float]:
    """
    Compute a deterministic, L2-normalized 1536-dim hybrid dense vector using
    signed feature hashing over weighted word unigrams, bigrams, and char n-grams.

    Provides true semantic/morphological recall without external API calls.
    """
    vec = np.zeros(EMBEDDING_DIM, dtype=np.float32)

    def _add_features(raw: str, weight: float, include_char_ngrams: bool = True) -> None:
        tokens = _tokenize(raw)
        for tok in tokens:
            idx, sign = _hash_feature(f"w:{tok}")
            vec[idx] += sign * weight
            if include_char_ngrams and len(tok) >= 4:
                padded = f"<{tok}>"
                for n in (3, 4):
                    for i in range(len(padded) - n + 1):
                        g_idx, g_sign = _hash_feature(f"c{n}:{padded[i:i+n]}")
                        vec[g_idx] += g_sign * (weight * 0.45)
        for a, b in zip(tokens, tokens[1:]):
            bi_idx, bi_sign = _hash_feature(f"bi:{a}_{b}")
            vec[bi_idx] += bi_sign * (weight * 1.15)

    if title:
        _add_features(title, 3.0)
    if keywords:
        _add_features(keywords, 2.5)
    if text:
        _add_features(text, 1.0)

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    else:
        # Uniform micro-fallback only for degenerate empty input
        vec[0] = 1.0
    return vec.tolist()


async def generate_patent_summary(patent: "Patent", db: AsyncSession) -> str | None:
    """
    Generate a concise structured summary for the patent and persist it.

    Uses OpenAI/Anthropic when active with available credits, otherwise uses the
    extractive NLP summarizer so listings always receive a clean technical summary.
    """
    prompt = (
        "Summarize this patent in 2-3 crisp sentences for an IP licensing marketplace. "
        "Cover: (1) core technical innovation, (2) mechanism, and (3) industrial application. "
        "Avoid generic marketing filler.\n\n"
        f"Title: {patent.title}\n"
        f"Keywords: {patent.keywords}\n"
        f"Description: {patent.description}"
    )

    summary: str | None = None

    if is_openai_available():
        try:
            import openai  # type: ignore
            client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
            response = await client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": "You are a senior patent analyst writing concise, technical marketplace summaries.",
                    },
                    {"role": "user", "content": prompt},
                ],
                max_tokens=220,
                temperature=0.3,
            )
            summary = (response.choices[0].message.content or "").strip() or None
            logger.info("OpenAI summary generated for patent #%d", patent.id)
        except Exception as exc:
            mark_openai_unavailable(exc)
            logger.warning(
                "OpenAI summary generation failed for patent #%d: %s — using extractive NLP summary.",
                patent.id,
                exc,
            )

    if summary is None and settings.anthropic_api_key:
        try:
            import anthropic  # type: ignore
            client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            response = await client.messages.create(
                model="claude-3-haiku-20240307",
                max_tokens=220,
                messages=[{"role": "user", "content": prompt}],
            )
            summary = response.content[0].text.strip() or None
            logger.info("Anthropic summary generated for patent #%d", patent.id)
        except Exception as exc:
            logger.warning(
                "Anthropic summary generation failed for patent #%d: %s — using extractive NLP summary.",
                patent.id,
                exc,
            )

    if summary is None:
        summary = _local_summary(patent)
        logger.info("Extractive NLP summary generated for patent #%d", patent.id)

    patent.ai_summary = summary
    await db.commit()
    await db.refresh(patent)
    vector_index.invalidate()
    return summary


async def generate_and_store_embedding(patent: "Patent", db: AsyncSession) -> bool:
    """
    Generate an embedding for the patent and store it in the embeddings table.

    Uses OpenAI `text-embedding-3-small` when available; falls back to
    `local-hybrid-1536` dense feature-hashed embeddings (never dead zero-vectors).
    Returns True if a real external LLM embedding was stored, False if local-hybrid.
    """
    from app.patents.exchange_models import Embedding

    text = f"{patent.title}\n\n{patent.description}\n\nKeywords: {patent.keywords}"
    if patent.ai_summary:
        text += f"\n\nSummary: {patent.ai_summary}"

    vector: list[float] | None = None
    model_name = "text-embedding-3-small"
    real_embedding = False

    if is_openai_available():
        try:
            import openai  # type: ignore
            client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
            response = await client.embeddings.create(model=model_name, input=text)
            vector = response.data[0].embedding
            real_embedding = True
            logger.info("OpenAI embedding generated for patent #%d (%d dims)", patent.id, len(vector))
        except Exception as exc:
            mark_openai_unavailable(exc)
            logger.warning("OpenAI embedding failed for patent #%d: %s — using local hybrid embedding.", patent.id, exc)

    if vector is None:
        vector = compute_local_embedding(
            f"{patent.description}\n{patent.ai_summary or ''}",
            title=patent.title,
            keywords=patent.keywords,
        )
        model_name = LOCAL_EMBEDDING_MODEL
        logger.info("Local hybrid embedding stored for patent #%d", patent.id)

    await db.execute(
        delete(Embedding).where(
            Embedding.source_type == "patent",
            Embedding.source_id == patent.id,
        )
    )

    embedding = Embedding(
        source_type="patent",
        source_id=patent.id,
        model_name=model_name,
        vector_json=json.dumps(vector),
    )
    db.add(embedding)
    await db.commit()
    vector_index.invalidate()

    return real_embedding
