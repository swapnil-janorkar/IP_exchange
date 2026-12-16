"""Organisation search history, in-app notifications and email outbox."""

import sqlalchemy as sa
from alembic import op

revision = "b2c3d4e5f607"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def _create_dashboard_table(name, *columns):
    # API startup may have already created these tables via metadata.create_all.
    # Adopt them without replacing inbox messages or search history.
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        if inspector.has_table(name):
            existing = {column["name"] for column in inspector.get_columns(name)}
            missing = {column.name for column in columns} - existing
            if missing:
                raise RuntimeError(f"{name} is missing required columns {sorted(missing)}")
            return
    op.create_table(name, *columns)


def upgrade():
    # Older Postgres databases predate the request-info workflow. The additive
    # value must survive downgrade because existing patents may already use it.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TYPE patent_status ADD VALUE IF NOT EXISTS 'ADDITIONAL_INFO_REQUESTED'")
    _create_dashboard_table(
        "search_history",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("query", sa.String(500), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("result_count", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_search_history_owner_id", "search_history", ["owner_id", "id"], if_not_exists=True)
    _create_dashboard_table(
        "notifications",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("recipient_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(48), nullable=False),
        sa.Column("message", sa.String(255), nullable=False),
        sa.Column("path", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("email_due_at", sa.DateTime(timezone=True)),
        sa.Column("email_sent_at", sa.DateTime(timezone=True)),
        sa.Column("email_attempts", sa.Integer, nullable=False),
    )
    op.create_index("ix_notifications_recipient_id", "notifications", ["recipient_id", "id"], if_not_exists=True)
    op.create_index("ix_notifications_due", "notifications", ["email_due_at"], if_not_exists=True)


def downgrade():
    op.drop_table("notifications")
    op.drop_table("search_history")
