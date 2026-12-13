-- Repair editions can be read and explicitly summarized, but must stay out of
-- subsequent automatic summary, transcript and speech preparation scans.
ALTER TABLE data.content_versions
    ADD COLUMN reading_repair boolean NOT NULL DEFAULT false;
ALTER TABLE data.content_versions
    ALTER COLUMN reading_repair SET DEFAULT (current_setting('dp.reading_repair', true) IS NOT DISTINCT FROM 'on');

CREATE OR REPLACE TRIGGER enqueue_summary AFTER INSERT ON data.content_versions
FOR EACH ROW WHEN (NOT NEW.reading_repair)
EXECUTE FUNCTION data.enqueue_summary();
