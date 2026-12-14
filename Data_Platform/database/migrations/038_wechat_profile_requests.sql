-- Short-lived, exact-name requests for one explicitly authorized Windows profile reader.
CREATE TABLE data.wechat_profile_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    account_name text NOT NULL CHECK (length(account_name) BETWEEN 1 AND 100),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL DEFAULT (clock_timestamp()+interval '45 seconds'),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN (
        'pending','reading','ok','wechat_not_found','wechat_ambiguous','wechat_cache_unavailable'
    )),
    candidate_id uuid REFERENCES data.follow_candidates ON DELETE SET NULL,
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships,
    UNIQUE (org_id,user_id,account_name)
);
CREATE INDEX expiring_wechat_requests ON data.wechat_profile_requests(expires_at);
GRANT SELECT, INSERT, UPDATE, DELETE ON data.wechat_profile_requests TO dp_app;
