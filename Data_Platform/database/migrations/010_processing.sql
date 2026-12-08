CREATE TABLE data.content_processing_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),content_id uuid NOT NULL,input_content_version integer NOT NULL,
    model_name text NOT NULL,prompt_version text NOT NULL,processing_status text NOT NULL
      CHECK(processing_status IN ('queued','running','succeeded','failed','revoked')),
    attempts integer NOT NULL DEFAULT 0,lease_id uuid,lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),processed_at timestamptz,error_message text,
    FOREIGN KEY(content_id,input_content_version) REFERENCES data.content_versions,
    UNIQUE(content_id,input_content_version,model_name,prompt_version)
);
CREATE INDEX processing_queue ON data.content_processing_runs(created_at) WHERE processing_status IN ('queued','running');
CREATE TABLE data.content_summaries (
    run_id uuid PRIMARY KEY REFERENCES data.content_processing_runs,
    summary text NOT NULL,keywords text[] NOT NULL,category text NOT NULL,tags text[] NOT NULL,
    entities text[] NOT NULL,viewpoints text[] NOT NULL
);
CREATE FUNCTION data.enqueue_summary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS(SELECT 1 FROM data.contents c JOIN data.retention_policies p ON p.source_id=c.source_id
              WHERE c.id=NEW.content_id AND p.kind='summary' AND p.storage_allowed)
       AND coalesce(NEW.snapshot->>'body_text','')<>'' THEN
        INSERT INTO data.content_processing_runs(content_id,input_content_version,model_name,prompt_version,processing_status)
        VALUES(NEW.content_id,NEW.version,'Qwen2.5-0.5B-Instruct-Q4_K_M','finance-zh-v1','queued')
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER enqueue_summary AFTER INSERT ON data.content_versions
FOR EACH ROW EXECUTE FUNCTION data.enqueue_summary();
