-- 020 D. No backfill, legacy read paths and automatic job triggers are untouched.
SET LOCAL lock_timeout='5s';
ALTER TABLE data.analysis_requests ADD COLUMN cancelled_at timestamptz;
ALTER TABLE data.analysis_tasks ADD CONSTRAINT analysis_job_manifest UNIQUE(id,manifest_id);

CREATE TABLE data.summary_generations (
    task_id uuid PRIMARY KEY, manifest_id uuid NOT NULL,
    source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL,
    generation_no bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    operation text NOT NULL CHECK(operation IN ('generate','refresh_summary','retry_failed')),
    origin text NOT NULL DEFAULT 'simulation' CHECK(origin='simulation'),
    input_sha256 text NOT NULL CHECK(length(input_sha256)=64),
    allow_partial boolean NOT NULL, steps jsonb NOT NULL DEFAULT '{}',
    retry_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(task_id,manifest_id) REFERENCES data.analysis_tasks(id,manifest_id) ON DELETE CASCADE,
    FOREIGN KEY(manifest_id,source_id) REFERENCES data.analysis_manifests(id,source_id) ON DELETE CASCADE,
    FOREIGN KEY(manifest_id,content_id,version) REFERENCES data.analysis_manifests(id,content_id,version) ON DELETE CASCADE,
    UNIQUE(task_id,source_id,content_id,version,generation_no)
);
CREATE INDEX generation_version ON data.summary_generations(source_id,content_id,version,generation_no DESC);
CREATE INDEX generation_manifest ON data.summary_generations(manifest_id);

CREATE TABLE data.summary_revisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid NOT NULL UNIQUE,
    source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL, generation_no bigint NOT NULL,
    summary text NOT NULL CHECK(length(summary) BETWEEN 1 AND 300),
    spoken_text_sha256 text NOT NULL CHECK(length(spoken_text_sha256)=64),
    model_revision text NOT NULL, prompt_version text NOT NULL, output_schema text NOT NULL,
    sections jsonb NOT NULL CHECK(sections->>'origin'='simulation' AND sections ? 'origin'),
    coverage_detail jsonb NOT NULL, published_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(task_id,source_id,content_id,version,generation_no)
        REFERENCES data.summary_generations(task_id,source_id,content_id,version,generation_no) ON DELETE CASCADE,
    UNIQUE(id,source_id,content_id,version,generation_no)
);
CREATE INDEX revisions_version ON data.summary_revisions(source_id,content_id,version,generation_no DESC);
CREATE TABLE data.summary_publications (
    source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL,
    revision_id uuid NOT NULL UNIQUE, generation_no bigint NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(source_id,content_id,version),
    FOREIGN KEY(revision_id,source_id,content_id,version,generation_no)
      REFERENCES data.summary_revisions(id,source_id,content_id,version,generation_no) ON DELETE CASCADE
);
CREATE TABLE data.summary_evidence (
    revision_id uuid NOT NULL REFERENCES data.summary_revisions ON DELETE CASCADE,
    evidence_id text NOT NULL CHECK(length(evidence_id)=64), kind text NOT NULL,
    location jsonb NOT NULL, claim_ids text[] NOT NULL,
    PRIMARY KEY(revision_id,evidence_id)
);

-- Retain charge audit facts only after revocation. No text, URLs, tokens or response bodies.
CREATE TABLE data.analysis_usage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), task_id uuid REFERENCES data.summary_generations ON DELETE SET NULL,
    org_id uuid NOT NULL, source_id uuid NOT NULL, content_id uuid NOT NULL, version integer NOT NULL,
    attempt_no integer NOT NULL CHECK(attempt_no>0), call_no integer NOT NULL CHECK(call_no>0),
    stage text NOT NULL CHECK(stage IN ('extract','synthesize')),
    provider text NOT NULL CHECK(provider='simulation'), provider_request_id text,
    price_version text NOT NULL, units jsonb NOT NULL DEFAULT '{}',
    reserved_cny numeric(18,8) NOT NULL CHECK(reserved_cny>=0),
    actual_cny numeric(18,8) CHECK(actual_cny>=0 AND actual_cny<=reserved_cny),
    state text NOT NULL CHECK(state IN ('reserved','sent','settled','released','unknown_charge')),
    latency_ms integer CHECK(latency_ms>=0), error_code text,
    started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
    UNIQUE(task_id,attempt_no,call_no), UNIQUE(provider,provider_request_id),
    CHECK((state='settled')=(actual_cny IS NOT NULL))
);
CREATE INDEX usage_budget_day ON data.analysis_usage(org_id,started_at,source_id,content_id);
CREATE INDEX usage_unknown ON data.analysis_usage(org_id,source_id,content_id) WHERE state='unknown_charge';
CREATE FUNCTION data.release_fusion_hold() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE data.analysis_usage SET state=CASE state WHEN 'sent' THEN 'unknown_charge' ELSE 'released' END,
      finished_at=now(),error_code='revoked' WHERE task_id=OLD.task_id AND state IN ('reserved','sent');
    RETURN OLD;
END $$;
CREATE TRIGGER release_fusion_hold BEFORE DELETE ON data.summary_generations
    FOR EACH ROW EXECUTE FUNCTION data.release_fusion_hold();
