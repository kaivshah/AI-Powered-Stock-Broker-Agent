# Stock Broker Agent

AI-powered portfolio signal system — upload your holdings, get BUY/HOLD/SELL/REDUCE
signals from a 4-agent LLM consensus (Analyst, Sentiment, Risk, Catalyst), receive
email alerts, and watch the system personalize itself to your behavior over time.


## Architecture

**Backend** (`backend/`)
- FastAPI REST API, async SQLAlchemy + Supabase (Postgres)
- Claude API-powered holdings parser (PDF/CSV/XLSX → structured positions)
- Multi-agent signal engine: 4 specialist LLM agents vote independently,
  reconciled by a meta-agent into a final consensus signal
- News (RSS) + social (Reddit/StockTwits) sentiment pipeline
- Email notifications via Resend, with one-click Traded/Skipped feedback links
- Phase 4 evaluation loop: tracks signal accuracy, personalizes per-user agent
  weights and confidence thresholds based on outcomes
- Celery + Redis for scheduled signal generation, outcome evaluation, and digests
- Rate limiting, Sentry monitoring, dead-letter queue for failed notifications

**Frontend** (`frontend/`)
- Next.js 14 (App Router) + TypeScript + Tailwind
- Portfolio view, signal history with feedback actions, accuracy report with
  Recharts visualizations (rolling hit rate, per-agent accuracy, weight drift)

---

## Local development setup

### 1. Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # fill in your own keys — see below
uvicorn app.main:app --reload
```
Runs at `http://localhost:8000` — API docs at `http://localhost:8000/docs`

### 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```
Runs at `http://localhost:3000`

Start the backend first — the dashboard proxies API calls to it via `next.config.js` rewrites.

### 3. Database

Run the migrations in `stock-broker-agent/app/db/migrations/` in order (001 → 005)
against your Supabase project via the SQL Editor.

### 4. Background jobs (optional for local dev)

```bash
cd backend
celery -A app.worker.celery_app worker --loglevel=info --pool=solo   # Windows needs --pool=solo
celery -A app.worker.celery_app beat --loglevel=info
```

---

## Environment variables

See `backend/.env.example` for the full list. You'll need accounts for:
- **Supabase** — Postgres database (use the Session Pooler connection string, not
  the direct connection, if your network has IPv6 connectivity issues)
- **Anthropic** — Claude API key for parsing and signal generation
- **Upstash / Redis** — caching + Celery broker
- **Resend** — transactional email delivery
- **Sentry** *(optional)* — error monitoring

---

## Security note

`.env` and `.env.local` files are gitignored at the repo root and must never be
committed. If credentials were ever pushed to a repository (even one later
deleted), rotate them — a deleted GitHub repo does not guarantee old commit
history is unrecoverable from forks, caches, or local clones.

---

## Project phases

1. **Foundation** — holdings parser, portfolio metrics, deterministic signal scoring
2. **Multi-agent AI** — 4 specialist agents + meta-agent consensus, news sentiment
3. **Notifications** — email alerts (Resend), one-click feedback links, daily digest
4. **Evaluation & personalization** — outcome tracking, per-user agent weight learning
5. **Dashboard & hardening** — Next.js UI, rate limiting, monitoring, dead-letter queue