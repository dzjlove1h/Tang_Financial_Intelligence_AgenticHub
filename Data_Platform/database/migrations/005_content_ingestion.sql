CREATE TABLE data.collection_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    config_id uuid NOT NULL REFERENCES data.collection_configs,
    operation_id uuid NOT NULL,
    mode text NOT NULL CHECK(mode IN ('initial','incremental','reconcile')),
    status text NOT NULL DEFAULT 'running' CHECK(status IN ('running','succeeded','failed','retrying','dead_letter')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz, cursor_id uuid,
    discovered_count integer NOT NULL DEFAULT 0, detail_count integer NOT NULL DEFAULT 0,
    error_reason text, UNIQUE(config_id,operation_id)
);
CREATE UNIQUE INDEX single_running_collection ON data.collection_runs(config_id)
    WHERE status IN ('running','retrying');
CREATE TABLE data.source_sync_states (
    config_id uuid PRIMARY KEY REFERENCES data.collection_configs, last_checked_at timestamptz,
    last_success_at timestamptz, last_new_content_at timestamptz,
    last_cursor uuid, consecutive_empty_runs integer NOT NULL DEFAULT 0
);
CREATE TABLE data.discovered_contents (
    config_id uuid NOT NULL REFERENCES data.collection_configs,
    input_id uuid NOT NULL REFERENCES data.manual_inputs,
    first_run_id uuid NOT NULL REFERENCES data.collection_runs,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','succeeded','failed')),
    PRIMARY KEY(config_id,input_id)
);
CREATE TABLE data.contents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), platform text NOT NULL REFERENCES data.platform_limits,
    source_id uuid NOT NULL REFERENCES data.sources, identity_key text NOT NULL,
    external_content_id text, title text NOT NULL, body_text text NOT NULL,
    source_url text, author_name text NOT NULL, published_at timestamptz, collected_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL CHECK(version>=1), content_hash text NOT NULL,
    content_type text NOT NULL DEFAULT 'article', language text, status text NOT NULL DEFAULT 'active',
    raw_object_key text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(platform,identity_key)
);
CREATE TABLE data.content_versions (
    content_id uuid NOT NULL REFERENCES data.contents, version integer NOT NULL,
    input_id uuid NOT NULL REFERENCES data.manual_inputs,
    snapshot jsonb NOT NULL, content_hash text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(content_id,version)
);
CREATE TABLE data.source_contents (
    source_id uuid NOT NULL REFERENCES data.sources, content_id uuid NOT NULL REFERENCES data.contents,
    PRIMARY KEY(source_id,content_id)
);
CREATE INDEX source_contents_by_article ON data.source_contents(content_id);
CREATE INDEX manual_inputs_by_source ON data.manual_inputs((payload->>'source_ref'),imported_at,id);
CREATE INDEX runs_by_config ON data.collection_runs(config_id,started_at DESC);
CREATE TABLE data.collection_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), content_id uuid NOT NULL, version integer NOT NULL,
    event_type text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(content_id,version) REFERENCES data.content_versions,
    UNIQUE(content_id,version,event_type)
);
