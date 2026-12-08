ALTER TABLE data.collection_runs ADD COLUMN attempt integer NOT NULL DEFAULT 1,
    ADD COLUMN max_attempts integer NOT NULL DEFAULT 4 CHECK(max_attempts BETWEEN 1 AND 12),
    ADD COLUMN retry_at timestamptz, ADD COLUMN error_class text,
    ADD COLUMN heartbeat_at timestamptz NOT NULL DEFAULT now();
CREATE TABLE data.run_failures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), run_id uuid NOT NULL REFERENCES data.collection_runs,
    attempt integer NOT NULL, error_class text NOT NULL, error_reason text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX due_collection_retry ON data.collection_runs(retry_at) WHERE status='retrying';
CREATE INDEX failure_history ON data.run_failures(run_id,occurred_at);
