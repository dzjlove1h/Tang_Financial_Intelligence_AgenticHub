CREATE TABLE data.wechat_feed_tasks (
    source_id uuid PRIMARY KEY REFERENCES data.sources ON DELETE CASCADE,
    enabled boolean NOT NULL,
    interval_seconds integer NOT NULL CHECK (interval_seconds BETWEEN 300 AND 604800),
    next_run_at timestamptz NOT NULL DEFAULT now(),
    last_checked_at timestamptz,
    latest_publication_at timestamptz,
    last_count integer NOT NULL DEFAULT 0,
    pending_ids text[] NOT NULL DEFAULT '{}',
    consecutive_failures integer NOT NULL DEFAULT 0,
    last_error text
);
CREATE INDEX due_wechat_feed_tasks ON data.wechat_feed_tasks(next_run_at) WHERE enabled;
