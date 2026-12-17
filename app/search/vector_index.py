"""
In-process L2-normalized NumPy vector index + TTL query-embedding cache.

Replaces O(N * D) JSON deserialization + pure-Python cosine loops on every
semantic search request with a single vectorized `M @ q` float32 BLAS dot product.
Coherence is validated via engine identity + lightweight `(count, max_updated)` check
so out-of-band DB updates (or isolated test engines) never serve stale patents.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
import logging
import threading
import time
from typing import TYPE_CHECKING

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from app.patents.models import Patent

logger = logging.getLogger(__name__)

_QUERY_CACHE_MAX = 256
_QUERY_CACHE_TTL_SECONDS = 900.0  # 15 minutes


@dataclass
class _Partition:
    patent_ids: list[int]
    patents: dict[int, "Patent"]
    matrix: np.ndarray  # shape (N, D), float32, L2-normalized rows


class VectorIndex:
    """Thread-safe normalized embedding matrix cache partitioned by model_name."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._partitions: dict[str, _Partition] = {}
        self._bind_id: int | None = None
        self._fingerprint: tuple | None = None
        self._dirty: bool = True
        self._query_cache: OrderedDict[tuple[str, str], tuple[float, np.ndarray]] = OrderedDict()

    def invalidate(self) -> None:
        with self._lock:
            self._dirty = True
            self._fingerprint = None
            self._partitions.clear()

    def invalidate_queries(self) -> None:
        with self._lock:
            self._query_cache.clear()

    def remove_patent(self, patent_id: int) -> None:
        """Evict patent after status or soft-delete change."""
        with self._lock:
            self._dirty = True
            self._fingerprint = None
            for part in self._partitions.values():
                part.patents.pop(patent_id, None)

    def get_cached_query(self, model_name: str, query: str) -> list[float] | None:
        key = (model_name, query.strip().lower())
        now = time.monotonic()
        with self._lock:
            entry = self._query_cache.get(key)
            if entry is None:
                return None
            ts, vec = entry
            if now - ts > _QUERY_CACHE_TTL_SECONDS:
                self._query_cache.pop(key, None)
                return None
            self._query_cache.move_to_end(key)
            return vec.tolist()

    def set_cached_query(self, model_name: str, query: str, vector: list[float]) -> None:
        key = (model_name, query.strip().lower())
        arr = np.asarray(vector, dtype=np.float32)
        with self._lock:
            self._query_cache[key] = (time.monotonic(), arr)
            self._query_cache.move_to_end(key)
            while len(self._query_cache) > _QUERY_CACHE_MAX:
                self._query_cache.popitem(last=False)

    async def ensure_loaded(self, db: AsyncSession, *, force: bool = False) -> None:
        from app.patents.exchange_models import Embedding
        from app.patents.models import Patent, PatentStatus

        bind_id = id(db.get_bind())
        patent_fp = (
            await db.execute(
                select(
                    func.count(Patent.id),
                    func.max(Patent.updated_at),
                ).where(
                    Patent.status == PatentStatus.LISTED,
                    Patent.deleted_at.is_(None),
                )
            )
        ).first()
        emb_count = await db.scalar(select(func.count(Embedding.id))) or 0
        fingerprint = (
            int(patent_fp[0] or 0) if patent_fp else 0,
            str(patent_fp[1]) if patent_fp and patent_fp[1] is not None else "",
            int(emb_count),
        )

        with self._lock:
            if (
                not force
                and not self._dirty
                and self._bind_id == bind_id
                and self._fingerprint == fingerprint
            ):
                return

        result = await db.execute(
            select(Embedding, Patent)
            .join(Patent, Embedding.source_id == Patent.id)
            .where(
                Embedding.source_type == "patent",
                Embedding.model_name != "placeholder-zero-1536",
                Patent.status == PatentStatus.LISTED,
                Patent.deleted_at.is_(None),
            )
        )
        rows = list(result.all())

        grouped_vecs: dict[str, list[np.ndarray]] = {}
        grouped_ids: dict[str, list[int]] = {}
        grouped_patents: dict[str, dict[int, Patent]] = {}

        for emb, patent in rows:
            try:
                raw = json.loads(emb.vector_json)
                vec = np.asarray(raw, dtype=np.float32)
            except Exception:
                continue
            if vec.ndim != 1 or vec.size == 0:
                continue
            norm = float(np.linalg.norm(vec))
            if norm <= 0.0:
                continue
            vec = vec / norm

            model = emb.model_name
            if model not in grouped_vecs:
                grouped_vecs[model] = []
                grouped_ids[model] = []
                grouped_patents[model] = {}
            grouped_vecs[model].append(vec)
            grouped_ids[model].append(patent.id)
            grouped_patents[model][patent.id] = patent

        new_partitions: dict[str, _Partition] = {}
        for model, vecs in grouped_vecs.items():
            dim = vecs[0].shape[0]
            aligned = [(pid, v) for pid, v in zip(grouped_ids[model], vecs) if v.shape[0] == dim]
            if not aligned:
                continue
            pids = [pid for pid, _ in aligned]
            matrix = np.vstack([v for _, v in aligned]).astype(np.float32, copy=False)
            new_partitions[model] = _Partition(
                patent_ids=pids,
                patents={pid: grouped_patents[model][pid] for pid in pids},
                matrix=matrix,
            )

        with self._lock:
            self._partitions = new_partitions
            self._bind_id = bind_id
            self._fingerprint = fingerprint
            self._dirty = False

    def available_models(self) -> set[str]:
        with self._lock:
            return set(self._partitions.keys())

    def search(
        self,
        query_vector: list[float],
        model_name: str,
        top_k: int | None = None,
    ) -> list[tuple["Patent", float]]:
        """Return (Patent, cosine_similarity) sorted descending for a vector space."""
        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q_norm <= 0.0:
            return []
        q = q / q_norm

        with self._lock:
            part = self._partitions.get(model_name)
            if part is None or part.matrix.shape[0] == 0:
                return []
            if part.matrix.shape[1] != q.shape[0]:
                return []
            scores = part.matrix @ q
            patent_ids = part.patent_ids
            patents = part.patents

        n = len(patent_ids)
        if top_k is not None and top_k < n:
            top_idx = np.argpartition(scores, -top_k)[-top_k:]
            top_idx = top_idx[np.argsort(scores[top_idx])[::-1]]
        else:
            top_idx = np.argsort(scores)[::-1]

        return [
            (patents[patent_ids[i]], float(max(0.0, min(1.0, scores[i]))))
            for i in top_idx
        ]


vector_index = VectorIndex()
