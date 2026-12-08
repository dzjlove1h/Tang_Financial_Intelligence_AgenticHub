CREATE TABLE data.quote_permissions (
    source_id uuid PRIMARY KEY REFERENCES data.sources,
    allow_article boolean NOT NULL, max_excerpt integer NOT NULL CHECK(max_excerpt BETWEEN 0 AND 12000),
    basis text NOT NULL, changed_by uuid NOT NULL REFERENCES identity.users, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE data.reference_grants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_id uuid NOT NULL REFERENCES data.sources,
    issued_by uuid NOT NULL REFERENCES identity.users, content_id uuid NOT NULL, version integer NOT NULL,
    operation_id uuid NOT NULL, reference_type text NOT NULL CHECK(reference_type IN ('article','highlight')),
    paragraph_id text, start_offset integer, end_offset integer, snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), revoked_at timestamptz,
    UNIQUE(issued_by,operation_id), FOREIGN KEY(content_id,version) REFERENCES data.content_versions
);
