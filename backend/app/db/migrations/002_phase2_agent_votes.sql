-- app/db/migrations/002_phase2_agent_columns.sql
--
-- Run in Supabase SQL Editor AFTER 001_initial_schema.sql
-- Adds Phase 2 multi-agent columns to the signals table.

ALTER TABLE signals
    ADD COLUMN IF NOT EXISTS agent_votes          TEXT,
    ADD COLUMN IF NOT EXISTS agent_agreement      FLOAT,
    ADD COLUMN IF NOT EXISTS news_sentiment_score FLOAT,
    ADD COLUMN IF NOT EXISTS news_headline_count  INTEGER;
    ADD COLUMN IF NOT EXISTS top_3_reasons_json     TEXT;

COMMENT ON COLUMN signals.agent_votes          IS 'JSON array of AgentVote objects from Phase 2 multi-agent pipeline';
COMMENT ON COLUMN signals.agent_agreement      IS '0-1 score: 1.0 = all agents agreed on direction';
COMMENT ON COLUMN signals.news_sentiment_score IS '-1 (bearish) to +1 (bullish) aggregate news sentiment';
COMMENT ON COLUMN signals.news_headline_count  IS 'Number of news articles analysed for this signal';