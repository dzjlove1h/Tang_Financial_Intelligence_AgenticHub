-- 015.1: the article scheduler never consumes these sources.
INSERT INTO data.platform_limits(platform,daily_calls,monthly_budget,daily_budget)
VALUES ('cls',0,0,0),('jin10',0,0,0);

CREATE TABLE data.flash_sources (
    org_id uuid NOT NULL,
    platform text NOT NULL CHECK (platform IN ('cls','jin10')),
    options jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(options)='object'),
    desired text NOT NULL DEFAULT 'running' CHECK(desired IN ('running','paused','stopped')),
    generation bigint NOT NULL DEFAULT 0,
    state text NOT NULL DEFAULT 'stopped'
        CHECK(state IN ('stopped','paused','connecting','running','retrying','blocked')),
    worker_started_at timestamptz,
    heartbeat_at timestamptz,
    connected_at timestamptz,
    collected_at timestamptz,
    received_at timestamptz,
    checkpoint jsonb,
    failures integer NOT NULL DEFAULT 0 CHECK(failures>=0),
    last_error text,
    next_retry_at timestamptz,
    event_floor bigint NOT NULL DEFAULT 0,
    PRIMARY KEY(org_id,platform),
    FOREIGN KEY(org_id,platform) REFERENCES data.collector_platform_settings
);

CREATE TABLE data.flash_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    platform text NOT NULL,
    trigger text NOT NULL CHECK(trigger IN ('stream','sync','backfill')),
    operation_id uuid,
    start_time timestamptz,
    end_time timestamptz,
    status text NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','running','retrying','succeeded','failed')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    inserted integer NOT NULL DEFAULT 0,
    updated integer NOT NULL DEFAULT 0,
    duplicates integer NOT NULL DEFAULT 0,
    compensated integer NOT NULL DEFAULT 0,
    rejected integer NOT NULL DEFAULT 0,
    FOREIGN KEY(org_id,platform) REFERENCES data.flash_sources,
    UNIQUE(org_id,platform,operation_id),
    CHECK(trigger<>'backfill' OR (start_time IS NOT NULL AND end_time>start_time AND end_time IS NOT NULL))
);
CREATE INDEX flash_run_history ON data.flash_runs(org_id,platform,created_at DESC,id DESC);
CREATE INDEX flash_pending ON data.flash_runs(org_id,platform,created_at) WHERE status IN ('queued','running','retrying');

CREATE TABLE data.flash_failures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES data.flash_runs,
    message_key text,
    stage text NOT NULL,
    reason text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retries integer NOT NULL DEFAULT 0,
    retryable boolean NOT NULL,
    next_retry_at timestamptz,
    status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','retrying','recovered','closed')),
    resolved_at timestamptz,
    range_start timestamptz,
    range_end timestamptz
);
CREATE INDEX flash_run_failures ON data.flash_failures(run_id,occurred_at DESC);
CREATE INDEX flash_recent_failures ON data.flash_failures(occurred_at DESC,id);

CREATE TABLE data.flash_news (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    platform text NOT NULL,
    message_key text NOT NULL,
    external_id text,
    published_at timestamptz NOT NULL,
    first_received_at timestamptz NOT NULL,
    version integer NOT NULL CHECK(version>0),
    content_hash text NOT NULL,
    important boolean NOT NULL,
    status text NOT NULL CHECK(status IN ('active','withdrawn')),
    category text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(org_id,platform) REFERENCES data.flash_sources,
    UNIQUE(org_id,platform,message_key)
);
CREATE INDEX flash_feed ON data.flash_news(org_id,published_at DESC,id DESC) WHERE status='active';
CREATE INDEX flash_channel ON data.flash_news(org_id,platform,published_at DESC,id DESC) WHERE status='active';
CREATE INDEX flash_important ON data.flash_news(org_id,published_at DESC,id DESC) WHERE status='active' AND important;
CREATE INDEX flash_expiry ON data.flash_news(org_id,platform,updated_at);

-- One durable event per version. Serialize event allocation with pg_advisory_xact_lock
-- before INSERT so a later committed event cannot hide an earlier transaction.
CREATE TABLE data.flash_versions (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    news_id uuid NOT NULL REFERENCES data.flash_news ON DELETE CASCADE,
    version integer NOT NULL CHECK(version>0),
    run_id uuid NOT NULL REFERENCES data.flash_runs,
    event_type text NOT NULL CHECK(event_type IN ('created','updated','withdrawn')),
    previous_important boolean NOT NULL,
    snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
    raw_entry jsonb,
    dom_seen_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL,
    parsed_at timestamptz NOT NULL,
    validation_ms double precision NOT NULL CHECK(validation_ms>=0),
    written_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    committed_at timestamptz,
    write_ms double precision CHECK(write_ms>=0),
    first_sent_at timestamptz,
    compensated boolean NOT NULL DEFAULT false,
    UNIQUE(news_id,version)
);
ALTER TABLE data.flash_news ADD CONSTRAINT flash_current_version
    FOREIGN KEY(id,version) REFERENCES data.flash_versions(news_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX flash_run_events ON data.flash_versions(run_id);
CREATE INDEX flash_event_times ON data.flash_versions(written_at);
CREATE INDEX flash_raw_expiry ON data.flash_versions(written_at) WHERE raw_entry IS NOT NULL;
