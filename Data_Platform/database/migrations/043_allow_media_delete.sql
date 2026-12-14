-- 036 shared an AFTER UPDATE handler with a BEFORE DELETE trigger.
-- Returning NULL in the latter vetoed the original DELETE, leaving stale references.
CREATE OR REPLACE FUNCTION data.detach_changed_page() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM data.analysis_tasks t USING data.analysis_blocks b
        WHERE b.object_id=OLD.id AND t.manifest_id=b.manifest_id;
    DELETE FROM data.analysis_bindings x USING data.analysis_blocks b
        WHERE b.object_id=OLD.id AND x.block_id=b.id;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NULL;
END $$;
