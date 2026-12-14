-- Platform evidence belongs to the member who requested the lookup.
CREATE TABLE data.follow_candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    platform text NOT NULL REFERENCES data.platform_limits,
    external_account_id text NOT NULL CHECK (length(external_account_id) BETWEEN 1 AND 160),
    profile jsonb NOT NULL CHECK(jsonb_typeof(profile)='object'),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL DEFAULT (clock_timestamp()+interval '10 minutes'),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX expiring_follow_candidates ON data.follow_candidates(expires_at);
CREATE INDEX member_follow_candidates ON data.follow_candidates(org_id,user_id,platform,external_account_id);

-- Keep idempotency separate from short-lived search results and native platform aliases.
CREATE TABLE data.follow_operations (
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    request_hash char(64) NOT NULL,
    source_id uuid NOT NULL,
    response_code integer NOT NULL CHECK (response_code IN (200,201,202)),
    response jsonb NOT NULL CHECK (jsonb_typeof(response)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id,operation_id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships,
    FOREIGN KEY (org_id,source_id) REFERENCES data.sources(org_id,id)
);
CREATE INDEX follow_operations_by_source ON data.follow_operations(source_id,created_at DESC);
CREATE INDEX following_by_source ON data.source_subscriptions(source_id) WHERE is_following;
GRANT SELECT, INSERT, DELETE ON data.follow_candidates TO dp_app;
GRANT SELECT, INSERT ON data.follow_operations TO dp_app;

-- A successful job can only point at a version actually linked to its source.
ALTER TABLE data.collector_jobs
    ADD COLUMN result_content_id uuid,
    ADD COLUMN result_version integer,
    ADD COLUMN result_state text CHECK (result_state IN ('stored','unchanged')),
    ADD COLUMN stop_requested boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT collector_result_complete CHECK (
        num_nonnulls(result_content_id,result_version,result_state) IN (0,3)
    ),
    ADD FOREIGN KEY(source_id,result_content_id) REFERENCES data.source_contents(source_id,content_id),
    ADD FOREIGN KEY(result_content_id,result_version) REFERENCES data.content_versions(content_id,version);
