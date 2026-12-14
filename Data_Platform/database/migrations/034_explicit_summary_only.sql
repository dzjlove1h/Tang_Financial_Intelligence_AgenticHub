-- Stage A. Keep historical results and explicit v1 operations intact.
-- Pausing the trigger also covers collectors that write directly via SQL.
ALTER TABLE data.content_versions DISABLE TRIGGER enqueue_summary;
