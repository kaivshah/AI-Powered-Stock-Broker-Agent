#!/usr/bin/env python3
"""
scripts/run_migrations.py

Applies SQL migration files in app/db/migrations/ against the configured
DATABASE_URL_SYNC, in filename order, tracking what's already been applied in
a `schema_migrations` table so re-runs are safe (idempotent).

Usage:
    python scripts/run_migrations.py
    python scripts/run_migrations.py --dry-run     # print what would run, don't execute
    python scripts/run_migrations.py --force 001   # re-run a specific migration by prefix

Connects using the synchronous psycopg2 driver (DATABASE_URL_SYNC), since
asyncpg's DDL execution semantics make raw multi-statement .sql files awkward
to run transactionally from async code. For Supabase, both the async
(DATABASE_URL) and sync (DATABASE_URL_SYNC) connection strings point at the
same database -- only the driver differs.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg2  # type: ignore

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "app" / "db" / "migrations"


def get_sync_dsn() -> str:
    dsn = os.environ.get("DATABASE_URL_SYNC")
    if dsn:
        return dsn
    try:
        from app.core.config import settings
        return settings.database_url_sync
    except Exception as e:
        print(f"Could not load DATABASE_URL_SYNC from environment or settings: {e}", file=sys.stderr)
        sys.exit(1)


def ensure_migrations_table(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename    TEXT PRIMARY KEY,
                applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )
    conn.commit()


def get_applied_migrations(conn) -> set:
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM schema_migrations;")
        return {row[0] for row in cur.fetchall()}


def apply_migration(conn, filepath: Path) -> None:
    sql_text = filepath.read_text()
    with conn.cursor() as cur:
        cur.execute(sql_text)
        cur.execute(
            "INSERT INTO schema_migrations (filename) VALUES (%s) ON CONFLICT DO NOTHING;",
            (filepath.name,),
        )
    conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SQL migrations against the configured database.")
    parser.add_argument("--dry-run", action="store_true", help="Print pending migrations without executing.")
    parser.add_argument("--force", metavar="PREFIX", help="Re-apply a specific migration by filename prefix.")
    args = parser.parse_args()

    if not MIGRATIONS_DIR.exists():
        print(f"Migrations directory not found: {MIGRATIONS_DIR}", file=sys.stderr)
        sys.exit(1)

    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not migration_files:
        print("No .sql migration files found. Nothing to do.")
        return

    dsn = get_sync_dsn()
    safe_display = dsn.split("@")[-1] if "@" in dsn else dsn
    print(f"Connecting to database ({safe_display})...")

    try:
        conn = psycopg2.connect(dsn)
    except Exception as e:
        print(f"Failed to connect to database: {e}", file=sys.stderr)
        print("Check DATABASE_URL_SYNC in your .env file.", file=sys.stderr)
        sys.exit(1)

    try:
        ensure_migrations_table(conn)
        applied = get_applied_migrations(conn)

        if args.force:
            applied = {f for f in applied if not f.startswith(args.force)}

        pending = [f for f in migration_files if f.name not in applied]

        if not pending:
            print("Database is up to date. No pending migrations.")
            return

        print(f"Found {len(pending)} pending migration(s):")
        for f in pending:
            print(f"  - {f.name}")

        if args.dry_run:
            print("\nDry run -- no changes applied.")
            return

        for f in pending:
            print(f"\nApplying {f.name} ...")
            try:
                apply_migration(conn, f)
                print(f"  OK -- {f.name} applied successfully.")
            except Exception as e:
                conn.rollback()
                print(f"  FAILED -- {f.name}: {e}", file=sys.stderr)
                print("Migration run aborted. Fix the error above and re-run.", file=sys.stderr)
                sys.exit(1)

        print("\nAll pending migrations applied successfully.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
