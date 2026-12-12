"""
One-shot script: backfill AI summaries for all VERIFIED and LISTED patents
that are missing a summary. Uses the same generate_patent_summary() logic
(local fallback when OpenAI has no credits).

Run with:  python backfill_summaries.py
"""

import asyncio
import sys

# Ensure all models are loaded before any query
import app.auth.models  # noqa: F401 — registers User mapper
import app.auth.refresh_token_models  # noqa: F401
import app.core.audit_models  # noqa: F401
import app.ipvexa.models  # noqa: F401

from app.core.database import AsyncSessionLocal
from app.patents.models import Patent, PatentStatus
from app.patents.exchange_models import Embedding  # noqa: F401 — registers Embedding
from app.ai.service import generate_patent_summary, generate_and_store_embedding
from sqlalchemy import select


async def backfill() -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Patent).where(
                Patent.status.in_([PatentStatus.VERIFIED, PatentStatus.LISTED])
            )
        )
        patents = list(result.scalars().all())

        if not patents:
            print("No VERIFIED or LISTED patents found.")
            return

        print(f"Found {len(patents)} patent(s) to process.\n")

        for patent in patents:
            has_summary = bool(patent.ai_summary)
            print(f"  Patent #{patent.id}: {patent.title[:50]!r}")
            print(f"    Status: {patent.status.value}  |  Has summary: {has_summary}")

            if not has_summary:
                print(f"    → Generating summary...")
                try:
                    summary = await generate_patent_summary(patent, db)
                    if summary:
                        print(f"    ✓ Summary ({len(summary)} chars): {summary[:100]}...")
                    else:
                        print(f"    ✗ generate_patent_summary returned None")
                except Exception as e:
                    print(f"    ✗ Error: {e}")
            else:
                print(f"    ✓ Already has summary: {patent.ai_summary[:80]}...")

            # Always ensure embedding exists
            print(f"    → Ensuring embedding...")
            try:
                real = await generate_and_store_embedding(patent, db)
                print(f"    ✓ Embedding {'real' if real else 'placeholder (no API credits)'}")
            except Exception as e:
                print(f"    ✗ Embedding error: {e}")

            print()

    print("Done.")


if __name__ == "__main__":
    asyncio.run(backfill())
