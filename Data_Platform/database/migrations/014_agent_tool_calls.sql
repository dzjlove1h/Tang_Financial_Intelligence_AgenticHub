CREATE TABLE data.agent_tool_calls (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL REFERENCES identity.organizations,
    user_id uuid NOT NULL REFERENCES identity.users,
    tool text NOT NULL,
    content_id uuid,
    requested_at timestamptz NOT NULL DEFAULT now(),
    status integer NOT NULL
);
CREATE INDEX agent_calls_by_actor ON data.agent_tool_calls(org_id, user_id, requested_at DESC);
