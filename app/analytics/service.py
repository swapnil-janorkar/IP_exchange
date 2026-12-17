"""
Analytics overview & natural-language analytics prompt engine.

Provides role-scoped SQL telemetry and grounds OpenAI or deterministic local
analytical responses strictly on live database metrics.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import logging

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import is_openai_available, mark_openai_unavailable
from app.auth.models import User, UserRole
from app.core.audit_models import AuditLog
from app.core.config import settings
from app.patents.exchange_models import (
    Deal,
    DealStatus,
    DocRequestStatus,
    Document,
    DocumentRequest,
    Embedding,
    ESignRequest,
    ESignStatus,
)
from app.patents.models import Patent, PatentStatus
from app.search.models import SearchHistory

logger = logging.getLogger(__name__)

PROMPT_TEMPLATES: dict[str, list[str]] = {
    "admin": [
        "Summarize patent verification and deal conversion bottlenecks.",
        "What technologies and search terms are buyers querying most?",
        "Show security anomalies, failed logins, or expired document events.",
        "How healthy is AI summary and semantic vector coverage?",
    ],
    "innovator": [
        "How are my patents progressing through verification and deals?",
        "Which deals are waiting on NDA, document requests, or e-signing?",
        "Do I have soft-deleted items or expiring shared documents?",
        "What AI summary and search readiness score does my portfolio have?",
    ],
    "organisation": [
        "Summarize my active deals, NDAs, and pending e-signatures.",
        "Which search queries and technology areas have I explored recently?",
        "Are any shared deal documents expiring soon or expired?",
        "What patent supply is currently listed on the marketplace?",
    ],
}


async def build_analytics_overview(db: AsyncSession, user: User) -> dict:
    """Compute role-scoped marketplace/portfolio telemetry from live SQL state."""
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)

    # Search telemetry (platform-wide for admin; personal for org; market demand summary for innovator)
    sh_query = select(SearchHistory.query, SearchHistory.mode, SearchHistory.result_count)
    if user.role == UserRole.ORGANISATION:
        sh_query = sh_query.where(SearchHistory.owner_id == user.id)
    search_rows = (await db.execute(sh_query.order_by(SearchHistory.id.desc()).limit(200))).all()
    top_queries = [
        {"query": q, "count": cnt}
        for q, cnt in Counter(r[0].strip() for r in search_rows if r[0]).most_common(6)
    ]
    mode_counts = dict(Counter(r[1] for r in search_rows))

    # Patent scope
    if user.role == UserRole.ADMIN:
        patent_filter = [Patent.deleted_at.is_(None)]
        trash_filter = [Patent.deleted_at.is_not(None)]
    elif user.role == UserRole.INNOVATOR:
        patent_filter = [Patent.deleted_at.is_(None), Patent.owner_id == user.id]
        trash_filter = [Patent.deleted_at.is_not(None), Patent.owner_id == user.id]
    else:
        patent_filter = [
            Patent.deleted_at.is_(None),
            Patent.status.in_([PatentStatus.LISTED, PatentStatus.SOLD]),
        ]
        trash_filter = None

    patents = list((await db.execute(select(Patent).where(*patent_filter))).scalars().all())
    patent_by_status = dict(Counter(p.status.value for p in patents))
    with_ai_summary = sum(1 for p in patents if bool(p.ai_summary))
    soft_deleted_patents = (
        int((await db.scalar(select(func.count(Patent.id)).where(*trash_filter))) or 0)
        if trash_filter is not None
        else 0
    )

    # Embedding coverage across active LISTED patents
    listed_ids = [p.id for p in patents if p.status == PatentStatus.LISTED]
    emb_models: dict[str, int] = {}
    if listed_ids:
        emb_rows = (
            await db.execute(
                select(Embedding.model_name)
                .where(Embedding.source_type == "patent", Embedding.source_id.in_(listed_ids))
            )
        ).scalars().all()
        emb_models = dict(Counter(emb_rows))

    # Deal scope
    deal_stmt = select(Deal)
    if user.role == UserRole.INNOVATOR:
        deal_stmt = deal_stmt.where(Deal.seller_id == user.id)
    elif user.role == UserRole.ORGANISATION:
        deal_stmt = deal_stmt.where(Deal.buyer_id == user.id)
    deals = list((await db.execute(deal_stmt)).scalars().all())
    deal_ids = [d.id for d in deals]
    deal_by_status = dict(Counter(d.status.value for d in deals))

    pending_doc_reqs = 0
    pending_esign_admin = 0
    pending_esign_parties = 0
    expired_docs = 0
    expiring_soon_docs = 0
    if deal_ids:
        pending_doc_reqs = int(
            (
                await db.scalar(
                    select(func.count(DocumentRequest.id)).where(
                        DocumentRequest.deal_id.in_(deal_ids),
                        DocumentRequest.status == DocRequestStatus.PENDING,
                    )
                )
            )
            or 0
        )
        esign_rows = (
            await db.execute(select(ESignRequest.status).where(ESignRequest.deal_id.in_(deal_ids)))
        ).scalars().all()
        es_counts = Counter(esign_rows)
        pending_esign_admin = es_counts.get(ESignStatus.PENDING_ADMIN, 0)
        pending_esign_parties = es_counts.get(ESignStatus.PENDING_PARTIES, 0)

        doc_exp_rows = (
            await db.execute(
                select(Document.access_expires_at).where(
                    Document.deal_id.in_(deal_ids),
                    Document.deleted_at.is_(None),
                    Document.access_expires_at.is_not(None),
                )
            )
        ).scalars().all()
        soon_cutoff = now + timedelta(hours=24)
        for exp in doc_exp_rows:
            exp_utc = exp.replace(tzinfo=timezone.utc) if exp.tzinfo is None else exp
            if exp_utc <= now:
                expired_docs += 1
            elif exp_utc <= soon_cutoff:
                expiring_soon_docs += 1

    # Activity & security counts
    audit_base = select(AuditLog).where(AuditLog.created_at >= since_24h)
    if user.role != UserRole.ADMIN:
        audit_base = audit_base.where(AuditLog.actor_id == user.id)
    recent_audit = list((await db.execute(audit_base)).scalars().all())
    failed_events_24h = sum(1 for a in recent_audit if a.outcome != "success")

    return {
        "role": user.role.value,
        "generated_at": now.isoformat(),
        "patents": {
            "total_active": len(patents),
            "by_status": patent_by_status,
            "with_ai_summary": with_ai_summary,
            "soft_deleted": soft_deleted_patents,
            "listed_embedding_models": emb_models,
        },
        "deals": {
            "total": len(deals),
            "by_status": deal_by_status,
            "pending_doc_requests": pending_doc_reqs,
            "esign_awaiting_admin": pending_esign_admin,
            "esign_awaiting_parties": pending_esign_parties,
            "expired_documents": expired_docs,
            "expiring_within_24h": expiring_soon_docs,
        },
        "search": {
            "total_recorded": len(search_rows),
            "by_mode": mode_counts,
            "top_queries": top_queries,
        },
        "security_and_activity": {
            "events_24h": len(recent_audit),
            "failures_24h": failed_events_24h,
        },
        "suggested_prompts": PROMPT_TEMPLATES.get(user.role.value, PROMPT_TEMPLATES["organisation"]),
    }


def _local_analytics_answer(prompt: str, metrics: dict, role: str) -> tuple[str, list[str]]:
    p = prompt.lower()
    patents = metrics["patents"]
    deals = metrics["deals"]
    search = metrics["search"]
    sec = metrics["security_and_activity"]
    highlights: list[str] = []

    if any(k in p for k in ("security", "anomal", "fail", "rate", "expir", "audit")):
        highlights.append(f"Events in last 24h: {sec['events_24h']} ({sec['failures_24h']} failures)")
        highlights.append(f"Expired shared documents: {deals['expired_documents']} (expiring <24h: {deals['expiring_within_24h']})")
        answer = (
            f"Over the last 24 hours, {sec['events_24h']} audited actions were recorded with "
            f"{sec['failures_24h']} failure/blocked events. Currently {deals['expired_documents']} "
            f"deal document(s) have expired access and {deals['expiring_within_24h']} will expire within 24 hours."
        )
        if sec["failures_24h"] > 0 or deals["expired_documents"] > 0:
            answer += " Review failed audit events or extend document access TTLs where diligence is ongoing."
        return answer, highlights

    if any(k in p for k in ("search", "query", "keyword", "demand", "tech")):
        top_q = ", ".join(f"{q['query']} ({q['count']})" for q in search["top_queries"][:4]) or "none yet"
        highlights.append(f"Recorded searches: {search['total_recorded']} (semantic: {search['by_mode'].get('semantic', 0)}, keyword: {search['by_mode'].get('keyword', 0)})")
        highlights.append(f"Top queries: {top_q}")
        listed_count = patents["by_status"].get("listed", 0)
        answer = (
            f"Recorded {search['total_recorded']} recent search queries across {listed_count} listed patent(s). "
            f"Top demand signals: {top_q}. Semantic embedding coverage spans "
            f"{sum(patents['listed_embedding_models'].values())} listed patent(s)."
        )
        return answer, highlights

    if any(k in p for k in ("delete", "trash", "recover")):
        highlights.append(f"Soft-deleted patents in trash: {patents['soft_deleted']}")
        answer = (
            f"There are currently {patents['soft_deleted']} soft-deleted patent(s) recoverable from trash. "
            f"Restoring a patent returns it to its prior lifecycle status and refreshes search availability."
        )
        return answer, highlights

    if any(k in p for k in ("bottleneck", "nda", "esign", "e-sign", "stalled", "deal")):
        init_n = deals["by_status"].get("initiated", 0)
        neg_n = deals["by_status"].get("negotiating", 0)
        pend_sig = deals["by_status"].get("pending_signature", 0)
        signed_n = deals["by_status"].get("signed", 0)
        done_n = deals["by_status"].get("completed", 0)
        highlights.append(f"Deals: {deals['total']} total ({done_n} completed, {signed_n} awaiting admin close)")
        highlights.append(f"Pending NDAs: {init_n} | Pending doc requests: {deals['pending_doc_requests']}")
        highlights.append(f"E-sign queue: {deals['esign_awaiting_admin']} awaiting admin, {deals['esign_awaiting_parties']} awaiting parties")
        bottlenecks = []
        if init_n:
            bottlenecks.append(f"{init_n} deal(s) waiting on mutual NDA completion")
        if deals["pending_doc_requests"]:
            bottlenecks.append(f"{deals['pending_doc_requests']} open diligence document request(s)")
        if deals["esign_awaiting_admin"]:
            bottlenecks.append(f"{deals['esign_awaiting_admin']} e-sign request(s) awaiting admin initiation")
        if deals["esign_awaiting_parties"] or pend_sig:
            bottlenecks.append(f"{deals['esign_awaiting_parties']} e-sign request(s) awaiting party signatures")
        if signed_n:
            bottlenecks.append(f"{signed_n} signed deal(s) ready for admin completion -> Sold")
        detail = "; ".join(bottlenecks) if bottlenecks else "no active bottlenecks detected"
        answer = f"Deal pipeline ({deals['total']} deals, {neg_n} negotiating, {done_n} completed): {detail}."
        return answer, highlights

    # Default executive overview tailored to role
    listed = patents["by_status"].get("listed", 0)
    sold = patents["by_status"].get("sold", 0)
    pending_ver = patents["by_status"].get("pending_verification", 0)
    highlights = [
        f"Patents ({role} scope): {patents['total_active']} active ({listed} listed, {sold} sold, {pending_ver} pending verification)",
        f"AI Summary coverage: {patents['with_ai_summary']}/{patents['total_active']}",
        f"Deals: {deals['total']} total ({deals['by_status'].get('completed', 0)} completed, {deals['pending_doc_requests']} pending doc requests)",
        f"Security (24h): {sec['events_24h']} audit events, {sec['failures_24h']} failures",
    ]
    answer = (
        f"Overview for {role}: {patents['total_active']} active patent(s) ({listed} listed, {sold} sold, "
        f"{pending_ver} awaiting review) with AI summaries on {patents['with_ai_summary']} item(s). "
        f"Across {deals['total']} deal(s), {deals['by_status'].get('completed', 0)} completed, "
        f"{deals['by_status'].get('signed', 0)} ready for final closing, and {deals['pending_doc_requests']} "
        f"document request(s) remain pending."
    )
    return answer, highlights


async def answer_analytics_prompt(db: AsyncSession, user: User, prompt: str) -> dict:
    """Answer a natural-language analytics prompt grounded strictly on live role metrics."""
    metrics = await build_analytics_overview(db, user)
    answer: str | None = None
    engine = "local_analyst"
    highlights: list[str] = []

    if is_openai_available():
        try:
            import openai  # type: ignore
            client = openai.AsyncOpenAI(api_key=settings.openai_api_key)
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an IP Exchange analytics assistant. Answer the user's question concisely "
                            "using ONLY the provided JSON telemetry. Never invent numbers. End with 1-2 actionable next steps."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Question: {prompt}\n\nLive Telemetry JSON:\n{json.dumps(metrics)}",
                    },
                ],
                max_tokens=260,
                temperature=0.2,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                answer = text
                engine = "openai"
                _, highlights = _local_analytics_answer(prompt, metrics, user.role.value)
        except Exception as exc:
            mark_openai_unavailable(exc)
            logger.warning("OpenAI analytics prompt failed, falling back to local_analyst: %s", exc)

    if answer is None:
        answer, highlights = _local_analytics_answer(prompt, metrics, user.role.value)

    return {
        "prompt": prompt,
        "engine": engine,
        "answer": answer,
        "highlights": highlights,
        "suggested_prompts": metrics["suggested_prompts"],
        "metrics": metrics,
    }
