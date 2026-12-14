-- A missing or replaced image only invalidates its own OCR. Preserve unaffected page
-- bindings until their original governance deadline; the next request builds a new manifest.
DROP TRIGGER invalidate_object_evidence ON data.content_objects;
CREATE FUNCTION data.detach_changed_page() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM data.analysis_tasks t USING data.analysis_blocks b
        WHERE b.object_id=OLD.id AND t.manifest_id=b.manifest_id;
    DELETE FROM data.analysis_bindings x USING data.analysis_blocks b
        WHERE b.object_id=OLD.id AND x.block_id=b.id;
    RETURN NULL;
END $$;
CREATE TRIGGER detach_changed_page AFTER UPDATE OF status,sha256,expires_at ON data.content_objects
FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status OR OLD.sha256 IS DISTINCT FROM NEW.sha256
                   OR OLD.expires_at IS DISTINCT FROM NEW.expires_at)
EXECUTE FUNCTION data.detach_changed_page();
-- A physical delete also cascades through analysis_blocks; invalidate any stale job first.
CREATE TRIGGER detach_deleted_page BEFORE DELETE ON data.content_objects
FOR EACH ROW EXECUTE FUNCTION data.detach_changed_page();
