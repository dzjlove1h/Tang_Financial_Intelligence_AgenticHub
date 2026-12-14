-- Only a V1 worker which has released its desktop lease creates a handoff.
CREATE TABLE data.wechat_link_jobs (
    job_id uuid PRIMARY KEY REFERENCES data.collector_jobs ON DELETE CASCADE,
    phase text NOT NULL CHECK (phase IN ('detail','ingestion','archive','done')),
    link jsonb NOT NULL CHECK (jsonb_typeof(link)='object'),
    handed_off_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    first_attempt integer NOT NULL CHECK (first_attempt>0),
    pending jsonb CHECK (jsonb_typeof(pending)='object'),
    result_key text,
    stored boolean NOT NULL DEFAULT false,
    CHECK (phase NOT IN ('archive','done') OR result_key IS NOT NULL),
    CHECK (phase <> 'done' OR pending IS NULL)
);
-- Bind aliases to an existing article of this source, never across subscriptions.
CREATE TABLE data.wechat_article_aliases (
    source_id uuid NOT NULL,
    article_key text NOT NULL CHECK (length(article_key) BETWEEN 1 AND 500),
    content_id uuid NOT NULL,
    PRIMARY KEY (source_id,article_key),
    FOREIGN KEY (source_id,content_id) REFERENCES data.source_contents(source_id,content_id)
        ON DELETE CASCADE
);
CREATE INDEX wechat_alias_target ON data.wechat_article_aliases(source_id,content_id);
GRANT SELECT, INSERT, UPDATE, DELETE ON data.wechat_link_jobs, data.wechat_article_aliases TO dp_app;
