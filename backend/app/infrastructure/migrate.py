"""Apply the SQL files in migrations/ in order. Usage: python -m app.infrastructure.migrate

Applied file names are recorded in schema_migrations so a rerun skips them. Run this with
the migration (owner) role, not the rfp_app role.
"""

from pathlib import Path

import os

import psycopg
from psycopg import sql

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def apply_migrations(conninfo: str) -> list[str]:
    applied_now: list[str] = []
    with psycopg.connect(conninfo, autocommit=False) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in migration_files():
            if path.name in done:
                continue
            conn.execute(path.read_text())
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied_now.append(path.name)
        app_password = os.environ.get("APP_DB_PASSWORD")
        if app_password:
            conn.execute(
                sql.SQL("ALTER ROLE rfp_app PASSWORD {}").format(sql.Literal(app_password))
            )
        conn.commit()
    return applied_now


if __name__ == "__main__":
    from app.config import get_settings

    print("applied:", apply_migrations(get_settings().database_url))
