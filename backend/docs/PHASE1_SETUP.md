# Phase 1 Setup Guide

## Prerequisites
- Python 3.12+
- Redis (for Celery task queue)
- Supabase project (or local Postgres for dev)
- Anthropic API key

## Quick Start (local dev with SQLite)

```bash
# 1. Clone and enter the project
git clone <repo> && cd stock-broker-agent

# 2. Create virtual environment
python -m venv .venv && source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy and fill in environment variables
cp .env.example .env
# Edit .env: set APP_SECRET_KEY, ANTHROPIC_API_KEY
# For local dev, leave DATABASE_URL as sqlite+aiosqlite:///./dev.db

# 5. Bootstrap the database and seed a demo user
python scripts/bootstrap_dev.py --seed-demo-user

# 6. Start the API
uvicorn app.main:app --reload
```

API docs available at: http://localhost:8000/docs

## Production Setup (Supabase)

```bash
# 1. Set env vars pointing at Supabase
export DATABASE_URL=postgresql+asyncpg://postgres:<password>@<host>:5432/postgres
export DATABASE_URL_SYNC=postgresql://postgres:<password>@<host>:5432/postgres

# 2. Run the SQL migration (creates all tables, enums, RLS policies)
python scripts/run_migrations.py

# 3. Start API and Celery worker
uvicorn app.main:app --host 0.0.0.0 --port 8000
celery -A app.worker.celery_app worker --loglevel=info
celery -A app.worker.celery_app beat --loglevel=info
```

## Running Tests

```bash
# Unit + integration tests (no network, no live DB required)
pytest tests/test_phase1.py -v

# Full end-to-end HTTP smoke test
APP_SECRET_KEY=test ANTHROPIC_API_KEY=test \
  DATABASE_URL=sqlite+aiosqlite:///./smoke.db \
  python scripts/smoke_test_api.py
```

## API Quick Reference

| Method | Path | Description |
|--------|------|-------------|
| POST | /api/v1/auth/register | Create account |
| POST | /api/v1/auth/login | Get JWT token |
| GET  | /api/v1/auth/me | Current user profile |
| POST | /api/v1/holdings/upload | Upload holding doc (PDF/CSV/XLSX) |
| GET  | /api/v1/holdings/snapshots | List all uploads |
| POST | /api/v1/signals/generate/{snapshot_id} | Generate BUY/HOLD/SELL signals |
| GET  | /api/v1/signals/ | List signals |
| POST | /api/v1/signals/{signal_id}/feedback | Path A: Traded or Skipped |
| GET  | /health | Health check |

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| APP_SECRET_KEY | Yes | JWT signing secret (min 32 chars) |
| ANTHROPIC_API_KEY | Yes | Claude API key for document parsing |
| DATABASE_URL | Yes | Async DB URL (asyncpg or aiosqlite) |
| DATABASE_URL_SYNC | Prod only | Sync URL for migration runner |
| REDIS_URL | Yes (Celery) | Redis connection string |
| SIGNAL_MIN_CONFIDENCE | No | Default: 0.65 (65%) |
| SIGNAL_EXPIRY_HOURS | No | Default: 4 hours |
