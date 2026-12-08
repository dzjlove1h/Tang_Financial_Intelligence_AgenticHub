ALTER TABLE data.manual_inputs ADD COLUMN body_erased_at timestamptz;
ALTER TABLE data.content_versions ADD COLUMN body_erased_at timestamptz;
CREATE FUNCTION data.enforce_manual_retention() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF coalesce(NEW.payload->>'body_text','') <> '' AND EXISTS (
        SELECT 1 FROM data.retention_policies p WHERE p.source_id::text=NEW.payload->>'source_ref'
        AND p.kind='body' AND NOT p.storage_allowed
    ) THEN
        RAISE EXCEPTION 'Source policy forbids body storage' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER manual_body_policy BEFORE INSERT OR UPDATE OF payload ON data.manual_inputs
FOR EACH ROW EXECUTE FUNCTION data.enforce_manual_retention();
CREATE FUNCTION data.body_visible(source_id_arg uuid, content_id_arg uuid, version_arg integer)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT NOT EXISTS (
        SELECT 1 FROM data.retention_policies p
        JOIN data.content_versions v ON v.content_id=content_id_arg AND v.version=version_arg
        JOIN data.manual_inputs i ON i.id=v.input_id
        WHERE p.source_id=source_id_arg AND p.kind='body' AND
            (NOT p.storage_allowed OR i.imported_at+make_interval(days=>p.retention_days)<=now())
    );
$$;
