-- ═══════════════════════════════════════════════════════════════════════════
--  SUPABASE SETUP — Moisturizer Bot Persistent Storage
-- ═══════════════════════════════════════════════════════════════════════════
--  Run this in the Supabase SQL Editor (Dashboard → SQL Editor → New query)
--  This creates the single table used by the bot for all persistent data.
-- ═══════════════════════════════════════════════════════════════════════════

-- Main data table: stores maps, configs, and settings as JSONB
CREATE TABLE IF NOT EXISTS bot_data (
    id         BIGSERIAL PRIMARY KEY,
    category   TEXT    NOT NULL,       -- 'maps', 'configs', or 'settings'
    name       TEXT    NOT NULL,       -- sanitized form name or setting key
    data       JSONB   NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- One entry per category+name combination
    UNIQUE(category, name)
);

-- Auto-update updated_at on row change
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS set_updated_at ON bot_data;
CREATE TRIGGER set_updated_at
    BEFORE UPDATE ON bot_data
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at();

-- Index for fast lookups by category
CREATE INDEX IF NOT EXISTS idx_bot_data_category ON bot_data(category);

-- ═══════════════════════════════════════════════════════════════════════════
--  SECURITY: Disable RLS (single-user bot, service_role key only)
-- ═══════════════════════════════════════════════════════════════════════════
-- The bot uses the service_role key (full access, bypasses RLS).
-- If you want extra safety, you can enable RLS and add a policy,
-- but for a private single-user bot this is unnecessary.
ALTER TABLE bot_data DISABLE ROW LEVEL SECURITY;

-- ═══════════════════════════════════════════════════════════════════════════
--  DONE! The bot will auto-seed this table with your form maps & configs
--  on first startup (reads from the local maps/ and configs/ directories).
-- ═══════════════════════════════════════════════════════════════════════════
