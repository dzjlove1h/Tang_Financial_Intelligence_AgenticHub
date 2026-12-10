CREATE TABLE data.collector_platform_settings (
    org_id uuid NOT NULL REFERENCES identity.organizations,
    platform text NOT NULL REFERENCES data.platform_limits,
    enabled boolean NOT NULL,
    PRIMARY KEY(org_id,platform)
);

CREATE TABLE data.collector_schedules (
    source_id uuid PRIMARY KEY REFERENCES data.sources ON DELETE CASCADE,
    enabled boolean NOT NULL,
    interval_seconds integer NOT NULL CHECK(interval_seconds BETWEEN 60 AND 604800),
    next_run_at timestamptz NOT NULL
);
CREATE INDEX due_collector_schedules ON data.collector_schedules(next_run_at) WHERE enabled;

CREATE TABLE data.collector_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES data.sources,
    operation_id uuid NOT NULL,
    trigger text NOT NULL CHECK(trigger IN ('manual','scheduled')),
    status text NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','running','retrying','succeeded','failed')),
    attempts integer NOT NULL DEFAULT 0,
    attempt_limit integer NOT NULL DEFAULT 3 CHECK(attempt_limit >= attempts),
    ready_at timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE(source_id,operation_id)
);
CREATE UNIQUE INDEX active_collector_job ON data.collector_jobs(source_id)
    WHERE status IN ('queued','running','retrying');
CREATE INDEX due_collector_jobs ON data.collector_jobs(ready_at) WHERE status IN ('queued','retrying');
CREATE INDEX collector_jobs_history ON data.collector_jobs(source_id,created_at DESC,id DESC);

CREATE TABLE data.collector_attempts (
    job_id uuid NOT NULL REFERENCES data.collector_jobs ON DELETE CASCADE,
    attempt integer NOT NULL,
    status text NOT NULL CHECK(status IN ('running','succeeded','failed')),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    retry_at timestamptz,
    errors jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(errors)='array'),
    PRIMARY KEY(job_id,attempt)
);
CREATE INDEX collector_attempt_failures ON data.collector_attempts(finished_at DESC,job_id,attempt)
    WHERE status='failed';
