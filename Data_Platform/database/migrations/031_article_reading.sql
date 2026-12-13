-- Versioned media attributes for display. No HTML or article text is duplicated here.
ALTER TABLE data.content_objects
    ADD COLUMN presentation jsonb CHECK (jsonb_typeof(presentation) = 'object');

UPDATE data.content_objects
    SET presentation = jsonb_build_object('role', substring(object_key from '/(cover|image|poster|video)-[^/]+$'))
    WHERE kind IN ('image','video') AND object_key ~ '/(cover|image|poster|video)-[^/]+$'
      AND status IN ('pending','reference','ready');

-- An explicit local archive repair must not launch cloud processing. Normal ingestion is unchanged.
CREATE OR REPLACE TRIGGER enqueue_summary AFTER INSERT ON data.content_versions
FOR EACH ROW WHEN (current_setting('dp.reading_repair',true) IS DISTINCT FROM 'on')
EXECUTE FUNCTION data.enqueue_summary();
