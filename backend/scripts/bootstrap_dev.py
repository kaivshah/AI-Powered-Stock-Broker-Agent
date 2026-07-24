#!/usr/bin/env python3
"""
scripts/bootstrap_dev.py

One-shot local development setup:
  1. Verifies required environment variables are present.
  2. Creates all tables via SQLAlchemy (init_db) -- works against SQLite for
     quick local testing, or Postgres/Supabase if DATABASE_URL points there.
  3. Optionally seeds a demo user for manual API testing.

This is the fast path for local dev (no psql / Supabase dashboard needed).
For production Supabase deployments, use scripts/run_migrations.py instead,
since it tracks applied migrations and includes RLS policies that
Base.metadata.create_all() does not set up.

Usage:
    python scripts/bootstrap_dev.py
    python scripts/bootstrap_dev.py --seed-demo-user
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

REQUIRED_ENV_VARS = ["APP_SECRET_KEY", "ANTHROPIC_API_KEY", "DATABASE_URL"]


def check_env() -> None:
    import os
    missing = [v for v in REQUIRED_ENV_VARS if not os.environ.get(v)]
    if missing:
        print("Missing required environment variables:")
        for v in missing:
            print(f"  - {v}")
        print("\nSet these in your .env file (see .env.example) or export them before running.")
        sys.exit(1)
    print("Required environment variables present.")


async def create_tables() -> None:
    # Import models first so they register with Base.metadata --
    # init_db() only creates tables for models that have been imported.
    import app.models  # noqa: F401  (registers User, HoldingsSnapshot, Holding, Signal, SignalOutcome)
    from app.core.database import init_db

    await init_db()
    print("Database tables created (or already exist).")


async def seed_demo_user() -> None:
    from app.core.database import AsyncSessionLocal
    from app.core.security import hash_password
    from app.models.user import User
    from sqlalchemy import select

    demo_email = "demo@stockbroker.local"
    demo_password = "DemoPassword123!"

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.email == demo_email))
        existing = result.scalar_one_or_none()
        if existing:
            print(f"Demo user already exists: {demo_email}")
            return

        user = User(
            email=demo_email,
            hashed_password=hash_password(demo_password),
            full_name="Demo User",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)

        print(f"Demo user created:")
        print(f"  email:    {demo_email}")
        print(f"  password: {demo_password}")
        print(f"  user_id:  {user.id}")
        print("\nLogin via POST /api/v1/auth/login with these credentials to get a JWT.")


async def main_async(seed: bool) -> None:
    await create_tables()
    if seed:
        await seed_demo_user()


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap local dev environment.")
    parser.add_argument("--seed-demo-user", action="store_true", help="Create a demo user for manual testing.")
    args = parser.parse_args()

    print("=== Stock Broker Agent -- Dev Bootstrap ===\n")
    check_env()
    asyncio.run(main_async(seed=args.seed_demo_user))
    print("\nBootstrap complete. Start the API with:")
    print("  uvicorn app.main:app --reload")


if __name__ == "__main__":
    main()
