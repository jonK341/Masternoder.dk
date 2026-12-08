-- ============================================================================
-- Platform events + identity/referral history.
-- ADDITIVE / IDEMPOTENT. Safe to re-run on every boot.
-- ============================================================================

PRAGMA journal_mode=WAL;

-- Append-only ops/audit stream (economy, login, shop, withdraw, agents, …)
CREATE TABLE IF NOT EXISTS platform_events (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id       TEXT,
  kind          TEXT    NOT NULL,
  source        TEXT,
  reference_id  TEXT,
  payload_json  TEXT,
  created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_platform_events_user_created
  ON platform_events(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_platform_events_kind_created
  ON platform_events(kind, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_platform_events_ref
  ON platform_events(reference_id);

-- History of device / social / provider → user_id links
CREATE TABLE IF NOT EXISTS user_identity_links (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id           TEXT    NOT NULL,
  link_type         TEXT    NOT NULL,
  link_value        TEXT    NOT NULL,
  is_current        INTEGER NOT NULL DEFAULT 1,
  first_seen_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  metadata_json     TEXT,
  UNIQUE (link_type, link_value, user_id)
);
CREATE INDEX IF NOT EXISTS ix_identity_links_user
  ON user_identity_links(user_id, link_type);
CREATE INDEX IF NOT EXISTS ix_identity_links_value
  ON user_identity_links(link_type, link_value);

-- Durable referral / attribution (beyond ephemeral onboarding fields)
CREATE TABLE IF NOT EXISTS user_referrals (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  referred_user_id  TEXT    NOT NULL,
  referrer_user_id  TEXT,
  referral_code     TEXT,
  referral_source   TEXT,
  referral_url      TEXT,
  landing_page      TEXT,
  campaign          TEXT,
  status            TEXT    NOT NULL DEFAULT 'attributed',
  qualified_at      TEXT,
  metadata_json     TEXT,
  created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (referred_user_id)
);
CREATE INDEX IF NOT EXISTS ix_referrals_referrer
  ON user_referrals(referrer_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_referrals_code
  ON user_referrals(referral_code);
