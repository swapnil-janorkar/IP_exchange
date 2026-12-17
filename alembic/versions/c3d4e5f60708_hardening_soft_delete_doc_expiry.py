"""Add soft-delete columns, document access expiry, and composite audit indexes."""

import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f60708"
down_revision = "b2c3d4e5f607"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("patents", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("patents", sa.Column("deleted_by", sa.Integer(), nullable=True))
    op.create_index("ix_patents_deleted_at", "patents", ["deleted_at"])

    op.add_column("documents", sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("deleted_by", sa.Integer(), nullable=True))
    op.create_index("ix_documents_access_expires_at", "documents", ["access_expires_at"])
    op.create_index("ix_documents_deleted_at", "documents", ["deleted_at"])

    op.create_index(
        "ix_audit_logs_resource_created",
        "audit_logs",
        ["resource_type", "resource_id", "created_at"],
    )
    op.create_index(
        "ix_audit_logs_actor_created",
        "audit_logs",
        ["actor_id", "created_at"],
    )


def downgrade():
    op.drop_index("ix_audit_logs_actor_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_resource_created", table_name="audit_logs")
    op.drop_index("ix_documents_deleted_at", table_name="documents")
    op.drop_index("ix_documents_access_expires_at", table_name="documents")
    op.drop_column("documents", "deleted_by")
    op.drop_column("documents", "deleted_at")
    op.drop_column("documents", "access_expires_at")
    op.drop_index("ix_patents_deleted_at", table_name="patents")
    op.drop_column("patents", "deleted_by")
    op.drop_column("patents", "deleted_at")
