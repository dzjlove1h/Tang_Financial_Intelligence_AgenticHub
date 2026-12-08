CREATE INDEX contents_fulltext ON data.contents USING gin (
    to_tsvector('simple',coalesce(title,'') || ' ' || coalesce(body_text,''))
);
CREATE TABLE data.retention_policies (
    source_id uuid NOT NULL REFERENCES data.sources,
    kind text NOT NULL CHECK(kind IN ('raw','image','video','audio','body','summary','embedding','log')),
    storage_allowed boolean NOT NULL DEFAULT false,
    export_allowed boolean NOT NULL DEFAULT false,
    retention_days integer CHECK(retention_days BETWEEN 1 AND 36500),
    basis text NOT NULL CHECK(length(trim(basis))>0),
    changed_by uuid NOT NULL REFERENCES identity.users, changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(source_id,kind)
);
CREATE TABLE data.content_objects (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), content_id uuid NOT NULL, version integer NOT NULL,
    kind text NOT NULL CHECK(kind IN ('raw','image','video','audio')),
    source_url text, object_key text UNIQUE, sha256 text, media_type text,
    status text NOT NULL CHECK(status IN ('reference','pending','ready','deleting','deleted')),
    created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz,
    FOREIGN KEY(content_id,version) REFERENCES data.content_versions
);
CREATE INDEX objects_for_version ON data.content_objects(content_id,version);
CREATE TABLE data.governance_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_id uuid NOT NULL REFERENCES data.sources,
    object_id uuid REFERENCES data.content_objects, actor_id uuid REFERENCES identity.users,
    action text NOT NULL, basis text NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now()
);
