-- Only WeChat has multiple implementations. Preserve the original choice on upgrade.
ALTER TABLE data.collector_platform_settings
    ADD COLUMN collector_type text CHECK (
        platform='wechat' AND collector_type IN ('weixinmp_v1','weixinmp_v2')
        OR collector_type IS NULL
    );
UPDATE data.collector_platform_settings SET collector_type='weixinmp_v1' WHERE platform='wechat';

ALTER TABLE data.collector_jobs
    ADD COLUMN collector_type text CHECK (collector_type IN ('weixinmp_v1','weixinmp_v2'));
UPDATE data.collector_jobs j SET collector_type='weixinmp_v1'
FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
WHERE j.source_id=s.id AND a.platform='wechat';

-- NULL means the collector did not report observations, including pre-upgrade runs.
ALTER TABLE data.collector_attempts
    ADD COLUMN quality jsonb CHECK (jsonb_typeof(quality)='object');
