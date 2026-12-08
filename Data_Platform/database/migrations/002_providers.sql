CREATE TABLE data.platform_limits (
    platform text PRIMARY KEY,
    daily_calls integer NOT NULL CHECK (daily_calls >= 0),
    monthly_budget numeric(16,6) NOT NULL CHECK (monthly_budget >= 0),
    currency char(3) NOT NULL DEFAULT 'CNY'
);
CREATE TABLE data.providers (
    id text PRIMARY KEY,
    platform text NOT NULL REFERENCES data.platform_limits,
    adapter text NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    daily_calls integer NOT NULL CHECK (daily_calls >= 0),
    monthly_budget numeric(16,6) NOT NULL CHECK (monthly_budget >= 0),
    health_checked_at timestamptz
);
CREATE TABLE data.provider_endpoints (
    provider_id text NOT NULL REFERENCES data.providers,
    endpoint text NOT NULL,
    category text NOT NULL CHECK (category IN ('profile','list','detail','comment','media')),
    unit_cost numeric(16,6) NOT NULL CHECK (unit_cost >= 0),
    PRIMARY KEY (provider_id, endpoint)
);
CREATE TABLE data.provider_usage_records (
    attempt_id uuid PRIMARY KEY,
    provider_id text NOT NULL,
    endpoint text NOT NULL,
    source_ref text NOT NULL,
    request_id text,
    request_time timestamptz NOT NULL DEFAULT now(),
    response_status text NOT NULL DEFAULT 'reserved',
    is_billable boolean,
    unit_cost numeric(16,6) NOT NULL,
    total_cost numeric(16,6) NOT NULL CHECK (total_cost >= 0),
    currency char(3) NOT NULL,
    latency_ms integer CHECK (latency_ms >= 0),
    FOREIGN KEY (provider_id,endpoint) REFERENCES data.provider_endpoints
);
CREATE INDEX usage_by_provider_time ON data.provider_usage_records(provider_id,request_time);
CREATE TABLE data.manual_inputs (
    id uuid PRIMARY KEY REFERENCES data.provider_usage_records(attempt_id),
    payload jsonb NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO data.platform_limits(platform,daily_calls,monthly_budget)
VALUES ('xiaohongshu',1000,0),('wechat',1000,0),('x',1000,0),('douyin',1000,0);
INSERT INTO data.providers(id,platform,adapter,enabled,daily_calls,monthly_budget)
SELECT 'manual-' || platform,platform,'manual',true,1000,0 FROM data.platform_limits;
INSERT INTO data.provider_endpoints(provider_id,endpoint,category,unit_cost)
SELECT id,'manual_import','detail',0 FROM data.providers;
