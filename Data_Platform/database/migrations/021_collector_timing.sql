ALTER TABLE data.collector_attempts
    ADD COLUMN execution_ms bigint CHECK(execution_ms >= 0),
    ADD COLUMN stage_durations_ms jsonb NOT NULL DEFAULT '{}'
        CHECK(jsonb_typeof(stage_durations_ms) = 'object');
