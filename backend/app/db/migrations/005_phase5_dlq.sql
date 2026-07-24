-- app/db/migrations/005_phase5_dlq.sql
-- Run in Supabase SQL Editor AFTER 004_phase4_evaluation.sql

CREATE TABLE IF NOT EXISTS notification_dead_letters (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    signal_id          UUID REFERENCES signals(id) ON DELETE SET NULL,

    notification_type  VARCHAR(30) NOT NULL,      -- signal_alert | daily_digest | test
    recipient_email    VARCHAR(255) NOT NULL,
    subject            VARCHAR(500) NOT NULL,
    html_body          TEXT NOT NULL,

    failure_reason     TEXT NOT NULL,
    http_status        INTEGER,

    retry_count        INTEGER NOT NULL DEFAULT 0,
    max_retries        INTEGER NOT NULL DEFAULT 5,

    status             VARCHAR(20) NOT NULL DEFAULT 'pending',  -- pending|retrying|delivered|abandoned

    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_retry_at      TIMESTAMPTZ,
    resolved_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_dlq_user_id ON notification_dead_letters(user_id);
CREATE INDEX IF NOT EXISTS ix_dlq_status  ON notification_dead_letters(status);

ALTER TABLE notification_dead_letters ENABLE ROW LEVEL SECURITY;

DO $$ BEGIN
    CREATE POLICY "dlq_own_rows" ON notification_dead_letters
        FOR ALL USING (user_id = auth.uid());
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
