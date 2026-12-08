-- Register versioned embedding outputs only when an authorized vector worker is enabled.
CREATE TABLE data.content_embeddings (
    content_id uuid NOT NULL,
    input_content_version integer NOT NULL,
    paragraph_id text NOT NULL,
    model_name text NOT NULL,
    model_revision text NOT NULL,
    preprocessing_version text NOT NULL,
    dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 65536),
    embedding real[] NOT NULL CHECK (array_ndims(embedding) = 1 AND cardinality(embedding) = dimensions),
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (content_id, input_content_version, paragraph_id, model_name, model_revision, preprocessing_version),
    FOREIGN KEY (content_id, input_content_version) REFERENCES data.content_versions
);
REVOKE ALL ON data.content_embeddings FROM dp_app;
