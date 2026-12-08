CREATE TABLE data.speech_assets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), content_id uuid NOT NULL, version integer NOT NULL,
    model text NOT NULL, voice text NOT NULL, language text NOT NULL,
    object_id uuid NOT NULL REFERENCES data.content_objects, duration_seconds numeric NOT NULL CHECK(duration_seconds>0),
    generated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(content_id,version) REFERENCES data.content_versions,
    UNIQUE(content_id,version,model,voice,language)
);
