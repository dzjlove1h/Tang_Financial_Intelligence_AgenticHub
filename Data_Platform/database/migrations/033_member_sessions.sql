-- Keep all existing member UUIDs and the legacy CLI contract during cutover.
ALTER TABLE identity.organizations ADD COLUMN org_code text UNIQUE;
ALTER TABLE identity.memberships
    ALTER COLUMN key_hash DROP NOT NULL,
    ADD COLUMN status text NOT NULL DEFAULT 'legacy' CHECK(status IN ('legacy','invited','active','disabled')),
    ADD COLUMN legacy_until timestamptz DEFAULT (now()+interval '30 days'),
    ADD COLUMN auth_epoch bigint NOT NULL DEFAULT 1,
    ADD COLUMN revision bigint NOT NULL DEFAULT 1;

CREATE TABLE identity.member_credentials (
    org_id uuid NOT NULL, user_id uuid NOT NULL,
    login_key text NOT NULL CHECK (login_key ~ '^[a-z0-9][a-z0-9._-]{2,63}$'),
    password_hash text, password_changed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id,user_id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships,
    UNIQUE(org_id,login_key)
);
CREATE TABLE identity.member_profiles (
    org_id uuid NOT NULL, user_id uuid NOT NULL,
    nickname text NOT NULL CHECK (length(btrim(nickname)) BETWEEN 1 AND 40),
    bio text NOT NULL DEFAULT '' CHECK (length(bio)<=500),
    revision bigint NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE TABLE identity.member_avatars (
    org_id uuid NOT NULL, user_id uuid NOT NULL, payload bytea NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK(octet_length(payload) BETWEEN 1 AND 262144),
    PRIMARY KEY(org_id,user_id),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.member_profiles
);
CREATE TABLE identity.login_sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL, user_id uuid NOT NULL, auth_epoch bigint NOT NULL,
    token_hash bytea NOT NULL UNIQUE, device_label text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), last_seen_at timestamptz NOT NULL DEFAULT now(),
    reauthenticated_at timestamptz NOT NULL DEFAULT now(),
    idle_until timestamptz NOT NULL, expires_at timestamptz NOT NULL,
    revoked_at timestamptz, reason text,
    CHECK(idle_until<=expires_at),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX session_by_member ON identity.login_sessions(org_id,user_id,last_seen_at DESC)
    WHERE revoked_at IS NULL;
CREATE INDEX session_expiry ON identity.login_sessions(expires_at);
CREATE TABLE identity.password_tickets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL, user_id uuid NOT NULL, issuer_id uuid,
    purpose text NOT NULL CHECK(purpose IN ('activate','reset')),
    token_hash bytea NOT NULL UNIQUE, created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL, used_at timestamptz, invalidated_at timestamptz,
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,issuer_id) REFERENCES identity.memberships
);
CREATE UNIQUE INDEX one_open_ticket ON identity.password_tickets(org_id,user_id,purpose)
    WHERE used_at IS NULL AND invalidated_at IS NULL;
CREATE TABLE identity.auth_limits (
    bucket bytea PRIMARY KEY, attempts integer NOT NULL, reset_at timestamptz NOT NULL
);
CREATE INDEX auth_limits_expiry ON identity.auth_limits(reset_at);

CREATE SCHEMA audit;
CREATE TABLE audit.audit_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), created_at timestamptz NOT NULL DEFAULT now(),
    org_id uuid, actor_id uuid, actor_kind text NOT NULL, action text NOT NULL,
    object_id uuid, request_id uuid NOT NULL, result text NOT NULL,
    origin_digest text,
    FOREIGN KEY(org_id,actor_id) REFERENCES identity.memberships
);
CREATE INDEX audit_by_org_time ON audit.audit_logs(org_id,created_at DESC,id);
CREATE INDEX audit_by_request ON audit.audit_logs(request_id);
CREATE TABLE identity.ownership_changes (
    batch_id uuid NOT NULL, org_id uuid NOT NULL, source_id uuid NOT NULL,
    original_owner uuid NOT NULL, approved_by uuid NOT NULL, basis_ref text NOT NULL,
    content_ids uuid[] NOT NULL, executed_at timestamptz NOT NULL DEFAULT now(),
    reverted_at timestamptz, PRIMARY KEY(batch_id,source_id),
    FOREIGN KEY(org_id,original_owner) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,approved_by) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,source_id) REFERENCES data.sources(org_id,id)
);

GRANT USAGE ON SCHEMA identity,audit TO id_app;
GRANT SELECT ON identity.organizations,identity.users,identity.memberships TO id_app;
GRANT INSERT ON identity.users,identity.memberships TO id_app;
GRANT UPDATE (role,status,revision,auth_epoch,key_hash,legacy_until) ON identity.memberships TO id_app;
GRANT SELECT,INSERT,UPDATE ON identity.member_credentials,identity.member_profiles,
     identity.login_sessions,identity.password_tickets TO id_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON identity.member_avatars,identity.auth_limits TO id_app;
GRANT SELECT,INSERT ON audit.audit_logs TO id_app;
