ALTER TABLE data.retention_policies DROP CONSTRAINT retention_policies_kind_check;
ALTER TABLE data.retention_policies ADD CHECK(kind IN ('raw','image','video','audio','body','summary','embedding','log','transcript'));
CREATE TABLE data.content_transcripts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), object_id uuid NOT NULL REFERENCES data.content_objects,
    model_name text NOT NULL, prompt_version text NOT NULL DEFAULT 'media-v1',
    input_content_version integer NOT NULL, processing_status text NOT NULL DEFAULT 'queued'
        CHECK(processing_status IN ('queued','running','succeeded','failed','revoked')),
    transcript text, error_message text, processed_at timestamptz, lease_id uuid, lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(object_id,model_name)
);
