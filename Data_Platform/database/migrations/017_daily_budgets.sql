ALTER TABLE data.platform_limits
    ADD COLUMN daily_budget numeric(16,6) CHECK (daily_budget >= 0);

ALTER TABLE data.providers
    ADD COLUMN daily_budget numeric(16,6) CHECK (daily_budget >= 0);
