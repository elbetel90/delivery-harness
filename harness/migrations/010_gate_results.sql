CREATE TABLE gate_results (
  id INTEGER PRIMARY KEY,
  order_id TEXT NOT NULL,
  "pass" INTEGER NOT NULL,
  failing_ids TEXT NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  recorded_at TEXT NOT NULL
);

CREATE TRIGGER gate_results_no_update
BEFORE UPDATE ON gate_results
BEGIN
  SELECT RAISE(ABORT, 'gate_results is append-only');
END;

CREATE TRIGGER gate_results_no_delete
BEFORE DELETE ON gate_results
BEGIN
  SELECT RAISE(ABORT, 'gate_results is append-only');
END;

CREATE TRIGGER gate_results_builders_cannot_write
BEFORE INSERT ON gate_results
WHEN gate_writer() IS NOT 1
BEGIN
  SELECT RAISE(ABORT, 'builders cannot write gate_results');
END;

ALTER TABLE releases ADD COLUMN checks_approved_by TEXT;
ALTER TABLE releases ADD COLUMN checks_read TEXT;
