-- app/db/migrations/003_phase3_notifications.sql
-- Run in Supabase SQL Editor AFTER 002_phase2_agent_columns.sql

-- Phase 3: email notification preference columns on users table
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS email_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS notify_on_buy               BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS notify_on_sell              BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS notify_on_hold              BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS notify_on_reduce            BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS daily_digest_enabled        BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS min_confidence_for_email    FLOAT   NOT NULL DEFAULT 55.0;

COMMENT ON COLUMN users.email_notifications_enabled IS 'Master switch for all email notifications';
COMMENT ON COLUMN users.notify_on_buy               IS 'Send email when BUY signal generated';
COMMENT ON COLUMN users.notify_on_sell              IS 'Send email when SELL signal generated';
COMMENT ON COLUMN users.notify_on_hold              IS 'Send email when HOLD signal generated (default off)';
COMMENT ON COLUMN users.notify_on_reduce            IS 'Send email when REDUCE signal generated';
COMMENT ON COLUMN users.daily_digest_enabled        IS 'Send end-of-day digest email';
COMMENT ON COLUMN users.min_confidence_for_email    IS 'Minimum signal confidence to trigger email (0-100)';