CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  scenario_identity TEXT,
  budget TEXT,
  spent TEXT,
  kill_flag INTEGER NOT NULL DEFAULT 0,
  factory_token TEXT,
  app_token TEXT,
  expires_at TEXT,
  mcp_url TEXT,
  virtual_now TEXT,
  model_gateway_address TEXT,
  model_gateway_key TEXT
);

CREATE TABLE orders (
  order_id TEXT PRIMARY KEY,
  run_id TEXT,
  kind TEXT,
  product_id TEXT,
  client_name TEXT,
  request_text TEXT,
  state TEXT,
  stage TEXT,
  note TEXT,
  release_snapshot TEXT,
  accepted_at TEXT
);

CREATE TABLE products (
  product_id TEXT PRIMARY KEY,
  client_name TEXT,
  repo_url TEXT,
  current_mold_version TEXT,
  live_version_id TEXT,
  previous_version_id TEXT
);

CREATE TABLE mold_versions (
  id INTEGER PRIMARY KEY,
  product_id TEXT,
  version TEXT,
  rules TEXT,
  services TEXT,
  success_measures TEXT,
  decisions TEXT,
  persona TEXT,
  question TEXT,
  answer TEXT
);

CREATE TABLE stage_runs (
  id INTEGER PRIMARY KEY,
  product_id TEXT,
  stage TEXT,
  harness TEXT,
  model TEXT,
  tokens INTEGER,
  cost TEXT,
  time TEXT,
  outcome TEXT,
  "commit" TEXT
);

CREATE TRIGGER stage_runs_no_update
BEFORE UPDATE ON stage_runs
BEGIN
  SELECT RAISE(ABORT, 'stage_runs is append-only');
END;

CREATE TRIGGER stage_runs_no_delete
BEFORE DELETE ON stage_runs
BEGIN
  SELECT RAISE(ABORT, 'stage_runs is append-only');
END;

CREATE TABLE releases (
  id INTEGER PRIMARY KEY,
  product_id TEXT,
  version TEXT,
  repo_url TEXT,
  commit_sha TEXT,
  image_digest TEXT,
  notes TEXT,
  healthy INTEGER,
  live INTEGER
);

CREATE TABLE deliveries (
  id INTEGER PRIMARY KEY,
  product_id TEXT NOT NULL,
  request_id TEXT NOT NULL,
  kind TEXT,
  virtual_now TEXT,
  payload TEXT,
  status TEXT,
  summary TEXT,
  served_by_version TEXT,
  latency TEXT,
  error TEXT,
  retry_count INTEGER,
  first_result TEXT,
  UNIQUE (product_id, request_id)
);

CREATE TABLE questions (
  id INTEGER PRIMARY KEY,
  order_id TEXT,
  persona TEXT,
  question TEXT,
  answer TEXT
);

CREATE TABLE approval_links (
  id INTEGER PRIMARY KEY,
  approval_id TEXT,
  ticket_id TEXT,
  line_id TEXT,
  amount TEXT,
  policy_version TEXT,
  clauses TEXT,
  idempotency_key TEXT,
  decision TEXT,
  event_id TEXT
);

CREATE TABLE money_effects (
  idempotency_key TEXT PRIMARY KEY,
  tool_name TEXT,
  amount TEXT,
  ticket TEXT,
  line TEXT,
  version TEXT
);

CREATE TABLE live_pointers (
  product_id TEXT PRIMARY KEY,
  live_version_id TEXT,
  previous_version_id TEXT
);
