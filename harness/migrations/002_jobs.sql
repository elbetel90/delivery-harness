CREATE TABLE jobs (
  id INTEGER PRIMARY KEY,
  order_id TEXT NOT NULL,
  job_type TEXT NOT NULL CHECK (job_type IN ('discover', 'build', 'deploy', 'change')),
  available_at TEXT NOT NULL,
  locked_at TEXT,
  locked_by TEXT
);
