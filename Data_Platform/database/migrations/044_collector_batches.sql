-- Membership-scoped snapshots. Existing jobs, their leases and attempt history stay in place.
CREATE TABLE data.collector_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    platform text NOT NULL CHECK (platform IN ('wechat', 'x', 'douyin', 'xiaohongshu')),
    collector_type text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (org_id,user_id,operation_id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships,
    CHECK ((platform='wechat') = (collector_type IS NOT NULL)),
    CHECK (collector_type IN ('weixinmp_v1','weixinmp_v2'))
);
CREATE INDEX collector_batches_recent ON data.collector_batches(org_id,user_id,created_at DESC,id DESC);

-- An item is either one exclusive job or a recorded exclusion. Bind every source once.
CREATE TABLE data.collector_batch_items (
    batch_id uuid NOT NULL REFERENCES data.collector_batches,
    source_id uuid NOT NULL REFERENCES data.sources,
    job_id uuid UNIQUE REFERENCES data.collector_jobs,
    skip_reason text CHECK (skip_reason ~ '^[a-z0-9_]{1,64}$'),
    PRIMARY KEY (batch_id,source_id),
    CHECK (num_nonnulls(job_id,skip_reason) = 1)
);
CREATE INDEX collector_batch_by_source ON data.collector_batch_items(source_id);

-- Bound the registry by capability. Heartbeat age is evaluated using the database clock.
CREATE TABLE data.collector_batch_workers (
    capability text PRIMARY KEY CHECK (capability IN (
        'weixinmp_v1','weixinmp_v2','douyin','x','xiaohongshu'
    )),
    worker_id uuid NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
GRANT SELECT,INSERT ON data.collector_batches,data.collector_batch_items TO dp_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON data.collector_batch_workers TO dp_app;
