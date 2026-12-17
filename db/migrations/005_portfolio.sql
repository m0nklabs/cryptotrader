-- Migration 005: Portfolio tracking tables
--
-- Creates tables for:
-- - Portfolio snapshots (equity curve, performance metrics)
-- - Position history (audit trail of position changes)
-- - Balance snapshots (cash balances over time)
--
-- Run after: 001_ai_tables.sql, 002_coin_dossier.sql, 003_ai_budget_config.sql
--
-- An existing portfolio_snapshots table created by an older db/schema.sql has the
-- columns exchange, total_value, positions_value and snapshot_time. This migration
-- converts it to the shape below before creating the index, so it also works on a
-- database that was initialized from that older schema (issue #511).

BEGIN;

-- Portfolio snapshots for equity curve tracking
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMP NOT NULL,
    total_equity DECIMAL(20, 8) NOT NULL,
    cash_balance DECIMAL(20, 8) NOT NULL,
    position_value DECIMAL(20, 8) NOT NULL,
    unrealized_pnl DECIMAL(20, 8) NOT NULL,
    realized_pnl DECIMAL(20, 8) NOT NULL,
    total_pnl DECIMAL(20, 8) NOT NULL,
    quote_currency VARCHAR(10) DEFAULT 'USDT',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Convert a legacy portfolio_snapshots table (created by the old schema.sql) to the
-- shape above. CREATE TABLE IF NOT EXISTS above is a no-op when the table already
-- exists, so the renames, backfills and type changes have to happen explicitly.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'snapshot_time'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'timestamp'
    ) THEN
        ALTER TABLE portfolio_snapshots RENAME COLUMN snapshot_time TO timestamp;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'total_value'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'total_equity'
    ) THEN
        ALTER TABLE portfolio_snapshots RENAME COLUMN total_value TO total_equity;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'positions_value'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'portfolio_snapshots'
          AND column_name = 'position_value'
    ) THEN
        ALTER TABLE portfolio_snapshots RENAME COLUMN positions_value TO position_value;
    END IF;
END
$$;

ALTER TABLE portfolio_snapshots ADD COLUMN IF NOT EXISTS total_pnl DECIMAL(20, 8);
UPDATE portfolio_snapshots
SET total_pnl = COALESCE(unrealized_pnl, 0) + COALESCE(realized_pnl, 0)
WHERE total_pnl IS NULL;
ALTER TABLE portfolio_snapshots ALTER COLUMN total_pnl SET NOT NULL;

ALTER TABLE portfolio_snapshots
    ADD COLUMN IF NOT EXISTS quote_currency VARCHAR(10) DEFAULT 'USDT';
UPDATE portfolio_snapshots SET quote_currency = 'USDT' WHERE quote_currency IS NULL;

-- Normalize the numeric types of a converted table to this migration's definition.
ALTER TABLE portfolio_snapshots
    ALTER COLUMN total_equity TYPE DECIMAL(20, 8),
    ALTER COLUMN cash_balance TYPE DECIMAL(20, 8),
    ALTER COLUMN position_value TYPE DECIMAL(20, 8),
    ALTER COLUMN unrealized_pnl TYPE DECIMAL(20, 8),
    ALTER COLUMN realized_pnl TYPE DECIMAL(20, 8);

-- Per-exchange snapshots are superseded by the account-wide shape; the legacy
-- index on (exchange, snapshot_time) is dropped with the column.
ALTER TABLE portfolio_snapshots DROP COLUMN IF EXISTS exchange;

CREATE INDEX IF NOT EXISTS idx_portfolio_snapshots_timestamp
    ON portfolio_snapshots(timestamp DESC);

-- Position history for audit trail
CREATE TABLE IF NOT EXISTS position_history (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMP NOT NULL,
    symbol VARCHAR(50) NOT NULL,
    exchange VARCHAR(50) NOT NULL,
    quantity DECIMAL(20, 8) NOT NULL,
    avg_entry_price DECIMAL(20, 8) NOT NULL,
    current_price DECIMAL(20, 8) NOT NULL,
    unrealized_pnl DECIMAL(20, 8) NOT NULL,
    realized_pnl DECIMAL(20, 8) NOT NULL,
    cost_basis VARCHAR(20) DEFAULT 'FIFO', -- FIFO, LIFO, or average
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_position_history_symbol_timestamp
    ON position_history(symbol, timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_position_history_timestamp
    ON position_history(timestamp DESC);

-- Balance snapshots for tracking cash over time
CREATE TABLE IF NOT EXISTS balance_snapshots (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMP NOT NULL,
    exchange VARCHAR(50) NOT NULL,
    currency VARCHAR(10) NOT NULL,
    available DECIMAL(20, 8) NOT NULL,
    reserved DECIMAL(20, 8) NOT NULL,
    total DECIMAL(20, 8) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_balance_snapshots_timestamp
    ON balance_snapshots(timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_balance_snapshots_exchange_currency
    ON balance_snapshots(exchange, currency, timestamp DESC);

COMMIT;
