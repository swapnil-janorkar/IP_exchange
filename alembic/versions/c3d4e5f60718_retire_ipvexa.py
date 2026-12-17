"""Retire the five unused IPVEXA tables only if all are empty."""

import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f60718"
down_revision = "b2c3d4e5f607"
branch_labels = None
depends_on = None

# Drop dependent tables first.
_TABLES = ("work_reports", "jobs", "service_requests", "services", "ipr_records")
_ENUMS = ("job_status", "service_request_status", "service_category", "ipr_record_status")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Keep the check and drops together even in an offline SQL script.
        op.execute(f"LOCK TABLE {', '.join(_TABLES)} IN ACCESS EXCLUSIVE MODE")
        populated = " OR ".join(f"EXISTS (SELECT 1 FROM {table})" for table in _TABLES)
        op.execute(f"""
            DO $$
            BEGIN
                IF {populated} THEN
                    RAISE EXCEPTION 'IPVEXA tables contain data. Migrate it before upgrading.';
                END IF;
            END;
            $$
        """)
    else:
        if op.get_context().as_sql:
            raise RuntimeError("Run this migration online to check for existing IPVEXA data.")
        if bind.dialect.name == "sqlite":
            # Start a write transaction before checking so no rows can arrive mid-upgrade.
            op.execute("UPDATE ipr_records SET id = id WHERE 0")
        for table in _TABLES:
            if bind.scalar(sa.text(f"SELECT 1 FROM {table} LIMIT 1")):
                raise RuntimeError(f"{table} contains data. Migrate it before upgrading.")

    for table in _TABLES:
        op.drop_table(table)
    if bind.dialect.name == "postgresql":
        for enum in _ENUMS:
            op.execute(f"DROP TYPE IF EXISTS {enum}")


def downgrade() -> None:
    # Restore the empty tables exactly as defined in revision a1b2c3d4e5f6.
    # ipr_records
    # ------------------------------------------------------------------
    op.create_table(
        "ipr_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("ip_type", sa.String(length=100), nullable=False, server_default="patent"),
        sa.Column(
            "status",
            sa.Enum(
                "IDEA",
                "UNDER_REVIEW",
                "ACCEPTED",
                "REJECTED",
                "COMPLETED",
                name="ipr_record_status",
            ),
            nullable=False,
            server_default="IDEA",
        ),
        sa.Column("admin_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_ipr_records_owner_id"), "ipr_records", ["owner_id"])
    op.create_index(op.f("ix_ipr_records_status"), "ipr_records", ["status"])

    # ------------------------------------------------------------------
    # services
    # ------------------------------------------------------------------
    op.create_table(
        "services",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "category",
            sa.Enum(
                "PATENT_FILING",
                "TRADEMARK",
                "COPYRIGHT",
                "TRADE_SECRET",
                "LICENSING",
                "CONSULTING",
                "OTHER",
                name="service_category",
            ),
            nullable=False,
        ),
        sa.Column("price_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["provider_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_services_provider_id"), "services", ["provider_id"])
    op.create_index(op.f("ix_services_category"), "services", ["category"])

    # ------------------------------------------------------------------
    # service_requests
    # ------------------------------------------------------------------
    op.create_table(
        "service_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requester_id", sa.Integer(), nullable=False),
        sa.Column("ipr_record_id", sa.Integer(), nullable=False),
        sa.Column("service_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "ACCEPTED",
                "IN_PROGRESS",
                "COMPLETED",
                "CANCELLED",
                name="service_request_status",
            ),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["ipr_record_id"], ["ipr_records.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["service_id"], ["services.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_service_requests_requester_id"), "service_requests", ["requester_id"])
    op.create_index(op.f("ix_service_requests_ipr_record_id"), "service_requests", ["ipr_record_id"])
    op.create_index(op.f("ix_service_requests_service_id"), "service_requests", ["service_id"])
    op.create_index(op.f("ix_service_requests_status"), "service_requests", ["status"])

    # ------------------------------------------------------------------
    # jobs
    # ------------------------------------------------------------------
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("service_request_id", sa.Integer(), nullable=False),
        sa.Column("assigned_to", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "OPEN",
                "IN_PROGRESS",
                "UNDER_REVIEW",
                "CLOSED",
                "CANCELLED",
                name="job_status",
            ),
            nullable=False,
            server_default="OPEN",
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["assigned_to"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["service_request_id"], ["service_requests.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_request_id"),
    )
    op.create_index(op.f("ix_jobs_assigned_to"), "jobs", ["assigned_to"])
    op.create_index(op.f("ix_jobs_status"), "jobs", ["status"])

    # ------------------------------------------------------------------
    # work_reports
    # ------------------------------------------------------------------
    op.create_table(
        "work_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("document_url", sa.String(length=512), nullable=True),
        sa.Column("document_mime_type", sa.String(length=100), nullable=True),
        sa.Column("document_size_bytes", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_work_reports_job_id"), "work_reports", ["job_id"])
