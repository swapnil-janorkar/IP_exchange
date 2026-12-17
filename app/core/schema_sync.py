"""
Idempotent runtime column/index synchronization for SQLite dev DBs and existing schemas.

`Base.metadata.create_all()` creates brand-new tables, but does not add new columns
or indexes to tables that already exist in `ipexchange_dev.db`. Running this helper
during app startup ensures zero manual migration friction while keeping Alembic
migrations in sync.
"""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

_COLUMN_ADDITIONS: dict[str, list[tuple[str, str]]] = {
    "patents": [
        ("deleted_at", "DATETIME"),
        ("deleted_by", "INTEGER"),
    ],
    "documents": [
        ("access_expires_at", "DATETIME"),
        ("deleted_at", "DATETIME"),
        ("deleted_by", "INTEGER"),
    ],
}

_INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS ix_patents_deleted_at ON patents (deleted_at)",
    "CREATE INDEX IF NOT EXISTS ix_documents_deleted_at ON documents (deleted_at)",
    "CREATE INDEX IF NOT EXISTS ix_documents_access_expires_at ON documents (access_expires_at)",
    "CREATE INDEX IF NOT EXISTS ix_audit_logs_resource_created ON audit_logs (resource_type, resource_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_audit_logs_actor_created ON audit_logs (actor_id, created_at)",
]


async def ensure_schema_upgrades(conn: AsyncConnection) -> None:
    """Safely add missing columns and indexes on startup."""
    dialect = conn.dialect.name
    for table, columns in _COLUMN_ADDITIONS.items():
        if dialect == "sqlite":
            rows = (await conn.execute(text(f"PRAGMA table_info('{table}')"))).fetchall()
            existing = {row[1] for row in rows}
        else:
            rows = (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = :t"
                    ),
                    {"t": table},
                )
            ).fetchall()
            existing = {row[0] for row in rows}

        if not existing:
            continue

        for col_name, col_type in columns:
            if col_name not in existing:
                sql_type = "TIMESTAMP WITH TIME ZONE" if (dialect != "sqlite" and col_type == "DATETIME") else col_type
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {sql_type}"))
                logger.info("Added missing column %s.%s", table, col_name)

    for stmt in _INDEX_STATEMENTS:
        await conn.execute(text(stmt))
