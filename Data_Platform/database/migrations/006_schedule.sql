ALTER TABLE data.collection_runs ADD COLUMN range_start timestamptz, ADD COLUMN range_end timestamptz;
CREATE TABLE data.local_schedules (
    config_id uuid PRIMARY KEY REFERENCES data.collection_configs,
    enabled boolean NOT NULL DEFAULT false,
    min_seconds integer NOT NULL CHECK(min_seconds BETWEEN 5 AND 604800),
    max_seconds integer NOT NULL CHECK(max_seconds BETWEEN min_seconds AND 604800),
    priority integer NOT NULL DEFAULT 1 CHECK(priority BETWEEN 1 AND 10),
    next_run_at timestamptz NOT NULL DEFAULT now(),
    operation_id uuid, lease_until timestamptz,
    consecutive_failures integer NOT NULL DEFAULT 0,
    last_error text, last_result_at timestamptz
);
CREATE INDEX due_local_schedules ON data.local_schedules(next_run_at) WHERE enabled;
CREATE TABLE data.reconciliations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_id uuid NOT NULL REFERENCES data.sources,
    range_start timestamptz NOT NULL, range_end timestamptz NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now(), sample_count integer NOT NULL,
    missing_count integer NOT NULL, reason text NOT NULL
);
