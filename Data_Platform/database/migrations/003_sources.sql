CREATE SCHEMA identity;
GRANT USAGE ON SCHEMA identity TO dp_app;
CREATE TABLE identity.organizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL UNIQUE
);
CREATE TABLE identity.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL
);
CREATE TABLE identity.memberships (
    org_id uuid NOT NULL REFERENCES identity.organizations,
    user_id uuid NOT NULL REFERENCES identity.users,
    role text NOT NULL CHECK (role IN ('member','admin')),
    key_hash text NOT NULL UNIQUE,
    PRIMARY KEY (org_id,user_id)
);
GRANT SELECT ON ALL TABLES IN SCHEMA identity TO dp_app;
CREATE TABLE data.source_accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    platform text NOT NULL REFERENCES data.platform_limits,
    external_account_id text,
    candidate_key text NOT NULL,
    display_name text NOT NULL,
    handle text,
    home_url text,
    UNIQUE(platform,candidate_key),
    UNIQUE(platform,external_account_id)
);
CREATE TABLE data.sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL REFERENCES identity.organizations,
    account_id uuid NOT NULL REFERENCES data.source_accounts,
    scope text NOT NULL CHECK (scope IN ('personal','organization')),
    owner_id uuid,
    created_by uuid NOT NULL,
    business_status text NOT NULL DEFAULT 'active' CHECK (business_status IN ('active','paused','archived')),
    access_status text NOT NULL DEFAULT 'unverified',
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (org_id,owner_id) REFERENCES identity.memberships(org_id,user_id),
    FOREIGN KEY (org_id,created_by) REFERENCES identity.memberships(org_id,user_id),
    CHECK ((scope='personal') = (owner_id IS NOT NULL)),
    UNIQUE (org_id,id),
    UNIQUE NULLS NOT DISTINCT (org_id,account_id,scope,owner_id)
);
CREATE TABLE data.source_subscriptions (
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    source_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(user_id,source_id),
    FOREIGN KEY (org_id,source_id) REFERENCES data.sources(org_id,id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships(org_id,user_id)
);
CREATE TABLE data.collection_configs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL UNIQUE REFERENCES data.sources,
    provider_id text NOT NULL REFERENCES data.providers,
    enabled boolean NOT NULL DEFAULT false
);
CREATE TABLE data.source_promotion_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES data.sources,
    requested_by uuid NOT NULL REFERENCES identity.users,
    reviewed_by uuid REFERENCES identity.users,
    decision text NOT NULL DEFAULT 'pending' CHECK (decision IN ('pending','approved','rejected')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    reviewed_at timestamptz,
    public_source_id uuid REFERENCES data.sources
);
CREATE UNIQUE INDEX pending_promotion ON data.source_promotion_requests(source_id) WHERE decision='pending';
CREATE TABLE data.source_actions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source_id uuid NOT NULL REFERENCES data.sources,
    actor_id uuid NOT NULL REFERENCES identity.users, action text NOT NULL, at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX accessible_sources ON data.sources(org_id,scope,owner_id);
CREATE INDEX source_history ON data.source_actions(source_id,at);
