-- A relay item answered once is answered the same way after a restart.
CREATE TABLE IF NOT EXISTS relay_answers (
  webhook_id TEXT PRIMARY KEY,
  kind TEXT,
  output TEXT,
  error TEXT,
  answered_at TEXT NOT NULL
);
