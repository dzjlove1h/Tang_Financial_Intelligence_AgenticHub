-- 015.9. Shared public menu only. The position is presentation order, not a vendor ID.
SET LOCAL lock_timeout = '3s';
CREATE TABLE data.flash_category_catalog (
    platform text NOT NULL REFERENCES data.platform_limits (platform)
        CHECK (platform IN ('cls', 'jin10')),
    category_name text NOT NULL
        CHECK (category_name = btrim(category_name) AND length(category_name) BETWEEN 1 AND 100),
    display_order smallint NOT NULL CHECK (display_order > 0),
    captured_at timestamptz NOT NULL,
    PRIMARY KEY (platform, category_name),
    UNIQUE (platform, display_order)
);
REVOKE INSERT, UPDATE, DELETE ON data.flash_category_catalog FROM dp_app;
GRANT SELECT ON data.flash_category_catalog TO dp_app;

-- https://www.jin10.com/ > 分类. Preserve the observed order and spelling.
INSERT INTO data.flash_category_catalog (platform, category_name, display_order, captured_at)
SELECT 'jin10', label, position_no, TIMESTAMPTZ '2026-12-14T21:25:13+08:00'
FROM (VALUES
    (1, '贵金属'),
    (2, '石油'),
    (3, '外汇'),
    (4, '期货'),
    (5, '科技'),
    (6, '地缘局势'),
    (7, '人物'),
    (8, '央行'),
    (9, '美股'),
    (10, '港股'),
    (11, 'A股'),
    (12, '基金'),
    (13, '投行机构'),
    (14, '债券'),
    (15, '政策'),
    (16, '经济数据'),
    (17, '公司'),
    (18, '灾害事故'),
    (19, '海外ETF'),
    (20, '国际期货'),
    (21, '其他股市')
) AS menu(position_no, label);
