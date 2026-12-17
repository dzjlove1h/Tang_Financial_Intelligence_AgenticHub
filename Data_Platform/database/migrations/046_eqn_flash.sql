-- 015.12. Extend the existing flash pipeline without changing historical DOM times.
SET LOCAL lock_timeout = '3s';
INSERT INTO data.platform_limits(platform,daily_calls,monthly_budget,daily_budget)
VALUES ('eqn',0,0,0);

ALTER TABLE data.flash_sources
    DROP CONSTRAINT flash_sources_platform_check,
    ADD CONSTRAINT flash_sources_platform_check CHECK (platform IN ('cls','jin10','eqn'));
ALTER TABLE data.flash_category_catalog
    DROP CONSTRAINT flash_category_catalog_platform_check,
    ADD CONSTRAINT flash_category_catalog_platform_check CHECK (platform IN ('cls','jin10','eqn'));

INSERT INTO data.flash_category_catalog(platform,category_name,display_order,captured_at)
SELECT 'eqn', label, position_no, TIMESTAMPTZ '2026-12-15T14:16:35+08:00'
FROM (VALUES (1,'价格异动'), (2,'OI价格异动'), (3,'加密重大行情')) AS channels(position_no,label);

ALTER TABLE data.flash_versions
    ALTER COLUMN dom_seen_at DROP NOT NULL,
    ADD CONSTRAINT flash_dom_time_check CHECK (
        dom_seen_at IS NOT NULL OR (snapshot->>'platform') IS NOT DISTINCT FROM 'eqn'
    );
