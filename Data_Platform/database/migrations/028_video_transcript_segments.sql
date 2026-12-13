ALTER TABLE data.content_transcripts
    ADD COLUMN attempts integer NOT NULL DEFAULT 0,
    ADD COLUMN retry_at timestamptz;

CREATE TABLE data.content_transcript_segments (
    transcript_id uuid NOT NULL REFERENCES data.content_transcripts(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('speech','frame')),
    start_ms integer NOT NULL CHECK (start_ms>=0),
    end_ms integer NOT NULL CHECK (end_ms>=start_ms),
    text text NOT NULL,
    PRIMARY KEY (transcript_id,kind,start_ms,end_ms)
);
