from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.core.config import settings
from app.core.database import Base


def test_dashboard_upgrade_after_api_startup(tmp_path, monkeypatch):
    database = tmp_path / "dashboard.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{database.as_posix()}")
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    command.upgrade(config, "a1b2c3d4e5f6")

    # Starting the API before upgrading creates the tables but leaves the
    # existing PostgreSQL patent_status type and Alembic revision unchanged.
    engine = sa.create_engine(f"sqlite:///{database.as_posix()}", poolclass=sa.pool.NullPool)
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
        conn.execute(sa.text(
            "INSERT INTO users (id, email, password_hash, role, is_active, is_verified) "
            "VALUES (1, 'admin@example.com', 'test', 'ADMIN', true, true)"
        ))
        conn.execute(sa.text(
            "INSERT INTO notifications (recipient_id, event, message, path, email_attempts) "
            "VALUES (1, 'pending_verification', 'Review patent', '/admin', 0)"
        ))

    command.upgrade(config, "b2c3d4e5f607")
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT version_num FROM alembic_version")) == "b2c3d4e5f607"
        assert conn.scalar(sa.text("SELECT message FROM notifications")) == "Review patent"
