-- app/db/migrations/004_phase4_evaluation.sql
-- Run in Supabase SQL Editor AFTER 003_phase3_notifications.sql

-- ── user_agent_weights ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS user_agent_weights (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_name       VARCHAR(20) NOT NULL,
    weight           FLOAT NOT NULL,
    default_weight   FLOAT NOT NULL,
    sample_size      INTEGER NOT NULL DEFAULT 0,
    rolling_accuracy FLOAT,
    cumulative_alpha FLOAT,
    last_updated     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, agent_name)
);

CREATE INDEX IF NOT EXISTS ix_user_agent_weights_user_id ON user_agent_weights(user_id);

-- ── signal_accuracy_log ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS signal_accuracy_log (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    signal_id               UUID NOT NULL UNIQUE REFERENCES signals(id) ON DELETE CASCADE,
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    ticker                  VARCHAR(20) NOT NULL,
    action                  VARCHAR(10) NOT NULL,
    confidence_pct          FLOAT NOT NULL,
    signal_price            FLOAT NOT NULL,
    sector                  VARCHAR(100),
    agent_agreement         FLOAT,

    action_taken            VARCHAR(20),
    skip_reason             VARCHAR(30),

    price_at_eval           FLOAT,
    pnl_pct                 FLOAT,
    baseline_pct            FLOAT,
    alpha                   FLOAT,
    was_correct             BOOLEAN,
    agent_correctness_json  TEXT,
    confidence_band         VARCHAR(20),

    evaluated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    signal_created_at       TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_signal_accuracy_log_user_id   ON signal_accuracy_log(user_id);
CREATE INDEX IF NOT EXISTS ix_signal_accuracy_log_evaluated ON signal_accuracy_log(evaluated_at DESC);

-- ── RLS ───────────────────────────────────────────────────────────────────────
ALTER TABLE user_agent_weights  ENABLE ROW LEVEL SECURITY;
ALTER TABLE signal_accuracy_log ENABLE ROW LEVEL SECURITY;

DO $$ BEGIN
    CREATE POLICY "weights_own_rows" ON user_agent_weights
        FOR ALL USING (user_id = auth.uid());
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE POLICY "accuracy_own_rows" ON signal_accuracy_log
        FOR ALL USING (user_id = auth.uid());
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ── outcome_pnl backfill columns (if not already added by 002) ───────────────
ALTER TABLE signal_outcomes
    ADD COLUMN IF NOT EXISTS price_1d             FLOAT,
    ADD COLUMN IF NOT EXISTS price_3d             FLOAT,
    ADD COLUMN IF NOT EXISTS price_7d             FLOAT,
    ADD COLUMN IF NOT EXISTS outcome_pnl_pct_1d   FLOAT,
    ADD COLUMN IF NOT EXISTS outcome_pnl_pct_3d   FLOAT,
    ADD COLUMN IF NOT EXISTS outcome_pnl_pct_7d   FLOAT,
    ADD COLUMN IF NOT EXISTS baseline_index_pct_1d FLOAT;