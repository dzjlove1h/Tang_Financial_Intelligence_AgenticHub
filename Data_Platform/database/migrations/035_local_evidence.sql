-- 020 B. No backfill. Ownership always follows the article's original source.
CREATE TABLE data.analysis_manifests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL,
    layout_source text NOT NULL CHECK (layout_source IN ('original','gallery','grouped','text','empty')),
    schema_version integer NOT NULL DEFAULT 1,
    manifest_sha256 text NOT NULL CHECK (length(manifest_sha256)=64),
    policy_revision text NOT NULL, expected jsonb NOT NULL,
    expires_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (source_id,content_id) REFERENCES data.source_contents ON DELETE CASCADE,
    FOREIGN KEY (content_id,version) REFERENCES data.content_versions ON DELETE CASCADE,
    UNIQUE(source_id,content_id,version,manifest_sha256,policy_revision),
    UNIQUE(id,source_id)
);
CREATE INDEX manifest_version ON data.analysis_manifests(content_id,version);
CREATE INDEX manifest_expiry ON data.analysis_manifests(expires_at) WHERE expires_at IS NOT NULL;

-- The object ID is checked against its exact version even for repeated occurrences.
CREATE UNIQUE INDEX objects_id_version ON data.content_objects(id,content_id,version);
ALTER TABLE data.analysis_manifests ADD UNIQUE(id,content_id,version);
CREATE TABLE data.analysis_blocks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    manifest_id uuid NOT NULL, source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal>0),
    block_kind text NOT NULL CHECK (block_kind IN ('paragraph','image','video','divider')),
    role text NOT NULL, paragraph_id text, object_id uuid, declared_ref text,
    page_no integer CHECK (page_no>0), text_sha256 text, media_sha256 text,
    availability text NOT NULL, metadata jsonb NOT NULL DEFAULT '{}',
    FOREIGN KEY (manifest_id,source_id) REFERENCES data.analysis_manifests(id,source_id) ON DELETE CASCADE,
    FOREIGN KEY (manifest_id,content_id,version) REFERENCES data.analysis_manifests(id,content_id,version) ON DELETE CASCADE,
    FOREIGN KEY (object_id,content_id,version) REFERENCES data.content_objects(id,content_id,version) ON DELETE CASCADE,
    UNIQUE(manifest_id,ordinal), UNIQUE(id,source_id,media_sha256)
);
CREATE INDEX analysis_blocks_object ON data.analysis_blocks(object_id) WHERE object_id IS NOT NULL;

CREATE TABLE data.media_analyses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_id uuid NOT NULL REFERENCES data.sources,
    media_sha256 text NOT NULL CHECK (media_sha256 ~ '^[a-f0-9]{64}$'),
    stage text NOT NULL, recipe_sha256 text NOT NULL, input_sha256 text NOT NULL,
    model_name text NOT NULL, model_revision text NOT NULL, result_sha256 text NOT NULL,
    result_meta jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(source_id,media_sha256,stage,input_sha256,recipe_sha256),
    UNIQUE(id,source_id,media_sha256)
);
CREATE TABLE data.analysis_bindings (
    block_id uuid NOT NULL, analysis_id uuid NOT NULL, source_id uuid NOT NULL,
    media_sha256 text NOT NULL, use_kind text NOT NULL DEFAULT 'local_ocr',
    PRIMARY KEY(block_id,analysis_id,use_kind),
    FOREIGN KEY(block_id,source_id,media_sha256) REFERENCES data.analysis_blocks(id,source_id,media_sha256) ON DELETE CASCADE,
    FOREIGN KEY(analysis_id,source_id,media_sha256) REFERENCES data.media_analyses(id,source_id,media_sha256) ON DELETE CASCADE
);
CREATE INDEX bindings_analysis ON data.analysis_bindings(analysis_id);
CREATE TABLE data.analysis_segments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    analysis_id uuid NOT NULL REFERENCES data.media_analyses ON DELETE CASCADE,
    seq integer NOT NULL CHECK (seq>0), kind text NOT NULL, text text NOT NULL,
    bbox jsonb NOT NULL, confidence numeric CHECK (confidence BETWEEN 0 AND 1),
    quality text NOT NULL, structured jsonb NOT NULL, UNIQUE(analysis_id,seq)
);

-- Only explicit version requests create a job. A completed file is its own checkpoint.
CREATE TABLE data.analysis_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    manifest_id uuid NOT NULL, source_id uuid NOT NULL, org_id uuid NOT NULL, user_id uuid NOT NULL,
    recipe_sha256 text NOT NULL, plan_sha256 text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN
        ('queued','running','succeeded','partial','failed','revoked')),
    lease_id uuid, lease_until timestamptz, attempts integer NOT NULL DEFAULT 0,
    checkpoint jsonb NOT NULL DEFAULT '{}', error_code text,
    created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
    FOREIGN KEY(manifest_id,source_id) REFERENCES data.analysis_manifests(id,source_id) ON DELETE CASCADE,
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships,
    UNIQUE(manifest_id,recipe_sha256),
    CHECK ((state='running')=(lease_id IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX evidence_pending ON data.analysis_tasks(created_at) WHERE state IN ('queued','running');
CREATE INDEX evidence_source ON data.analysis_tasks(source_id,state);
CREATE TABLE data.analysis_requests (
    org_id uuid NOT NULL, user_id uuid NOT NULL, operation_id uuid NOT NULL,
    task_id uuid NOT NULL REFERENCES data.analysis_tasks ON DELETE CASCADE,
    request_sha256 text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id,operation_id),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX evidence_request_task ON data.analysis_requests(task_id);

-- Invalidate bindings synchronously on withdrawal. File text cannot outlive its last binding.
CREATE FUNCTION data.discard_unbound_ocr() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM data.media_analyses a WHERE a.id=OLD.analysis_id AND NOT EXISTS
        (SELECT 1 FROM data.analysis_bindings b WHERE b.analysis_id=a.id);
    RETURN NULL;
END $$;
CREATE TRIGGER discard_unbound_ocr AFTER DELETE ON data.analysis_bindings
FOR EACH ROW EXECUTE FUNCTION data.discard_unbound_ocr();

CREATE FUNCTION data.invalidate_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='retention_policies' THEN
        IF OLD.kind IN ('body','image','summary','transcript') THEN
            DELETE FROM data.analysis_manifests WHERE source_id=OLD.source_id;
        END IF;
    ELSIF TG_TABLE_NAME='content_objects' THEN
        DELETE FROM data.analysis_manifests m USING data.analysis_blocks b
            WHERE b.object_id=OLD.id AND m.id=b.manifest_id;
    ELSIF TG_TABLE_NAME='content_versions' THEN
        DELETE FROM data.analysis_manifests WHERE content_id=OLD.content_id AND version=OLD.version;
    ELSE
        DELETE FROM data.analysis_manifests WHERE content_id=OLD.id;
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER invalidate_retained_evidence AFTER UPDATE OR DELETE ON data.retention_policies
FOR EACH ROW EXECUTE FUNCTION data.invalidate_evidence();
CREATE TRIGGER invalidate_object_evidence AFTER UPDATE OF status,sha256,expires_at OR DELETE ON data.content_objects
FOR EACH ROW EXECUTE FUNCTION data.invalidate_evidence();
CREATE TRIGGER invalidate_version_evidence AFTER UPDATE OF body_erased_at,snapshot ON data.content_versions
FOR EACH ROW EXECUTE FUNCTION data.invalidate_evidence();
CREATE TRIGGER invalidate_article_evidence AFTER UPDATE OF status,source_id ON data.contents
FOR EACH ROW WHEN (NEW.status<>'active' OR OLD.source_id<>NEW.source_id)
EXECUTE FUNCTION data.invalidate_evidence();
