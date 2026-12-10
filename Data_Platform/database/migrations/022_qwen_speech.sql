ALTER TABLE data.speech_assets
    ADD COLUMN text_source text NOT NULL DEFAULT 'article'
        CHECK (text_source IN ('article','summary')),
    ADD COLUMN input_sha256 text,
    DROP CONSTRAINT speech_assets_content_id_version_model_voice_language_key,
    ADD UNIQUE (content_id,version,model,voice,language,text_source);

CREATE TABLE data.speech_model_settings (
    org_id uuid PRIMARY KEY REFERENCES identity.organizations,
    enabled boolean NOT NULL
);

CREATE TABLE data.speech_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    content_id uuid NOT NULL,
    version integer NOT NULL,
    model text NOT NULL,
    voice text NOT NULL,
    language text NOT NULL,
    text_source text NOT NULL CHECK (text_source IN ('article','summary')),
    input_sha256 text NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','succeeded','failed','revoked')),
    attempts integer NOT NULL DEFAULT 0,
    ready_at timestamptz NOT NULL DEFAULT now(),
    lease_id uuid,
    lease_until timestamptz,
    error_code text,
    asset_id uuid REFERENCES data.speech_assets,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    FOREIGN KEY (content_id,version) REFERENCES data.content_versions,
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships
);
CREATE UNIQUE INDEX active_speech_job ON data.speech_jobs
    (org_id,content_id,version,model,voice,language,text_source,input_sha256)
    WHERE status IN ('queued','running');
CREATE INDEX ready_speech_jobs ON data.speech_jobs(ready_at,id) WHERE status='queued';
CREATE INDEX leased_speech_jobs ON data.speech_jobs(lease_until) WHERE status='running';
CREATE INDEX speech_assets_by_object ON data.speech_assets(object_id);

CREATE FUNCTION data.speech_text(content_id_arg uuid, version_arg integer, text_source_arg text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE text_source_arg
        WHEN 'article' THEN v.snapshot->>'body_text'
        WHEN 'summary' THEN (
            SELECT CASE WHEN r.processing_status='succeeded' THEN a.summary END
            FROM data.content_processing_runs r
            JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='summary'
            LEFT JOIN data.content_summaries a ON a.run_id=r.id
            WHERE r.content_id=c.id AND r.input_content_version=v.version AND p.storage_allowed
              AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now())
            ORDER BY r.created_at DESC,r.id DESC LIMIT 1
        ) END
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
    WHERE c.id=content_id_arg AND v.version=version_arg AND c.status='active'
      AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version);
$$;

CREATE FUNCTION data.speech_asset_valid(asset_id_arg uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM data.speech_assets s
        CROSS JOIN LATERAL (SELECT data.speech_text(s.content_id,s.version,s.text_source) AS body) t
        WHERE s.id=asset_id_arg AND nullif(btrim(t.body),'') IS NOT NULL
          AND (s.input_sha256 IS NULL OR s.input_sha256=encode(sha256(convert_to(t.body,'UTF8')),'hex'))
    );
$$;
