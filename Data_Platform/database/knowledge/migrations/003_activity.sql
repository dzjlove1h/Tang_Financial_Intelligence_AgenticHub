-- Interactions point to immutable targets. Neither notifications nor reports copy cited material.
CREATE TABLE community.reactions (
    org_id uuid NOT NULL, user_id uuid NOT NULL, target text NOT NULL, target_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('like','save')),
    seq bigint GENERATED ALWAYS AS IDENTITY, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id,target,target_id,action), UNIQUE(seq),
    CHECK(target IN ('posts','comments') OR (target='articles' AND action='like')),
    post_id uuid GENERATED ALWAYS AS (CASE WHEN target='posts' THEN target_id END) STORED,
    comment_id uuid GENERATED ALWAYS AS (CASE WHEN target='comments' THEN target_id END) STORED,
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,post_id) REFERENCES community.posts,
    FOREIGN KEY(org_id,comment_id) REFERENCES community.comments
);
CREATE INDEX reaction_totals ON community.reactions(org_id,target,target_id,action);
CREATE INDEX reaction_library ON community.reactions(org_id,user_id,action,seq DESC);

CREATE TABLE community.notifications (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_id uuid NOT NULL, recipient uuid NOT NULL, actor_id uuid NOT NULL,
    actor_name text NOT NULL, kind text NOT NULL CHECK(kind IN ('like','reply','comment','quote')),
    target text NOT NULL CHECK(target IN ('posts','comments')), target_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), read_at timestamptz,
    CHECK(recipient<>actor_id), UNIQUE(org_id,recipient,actor_id,kind,target,target_id),
    FOREIGN KEY(org_id,recipient) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,actor_id) REFERENCES identity.memberships
);
CREATE INDEX notification_inbox ON community.notifications(org_id,recipient,seq DESC);
CREATE INDEX unread_notifications ON community.notifications(org_id,recipient,kind,seq DESC) WHERE read_at IS NULL;

CREATE TABLE community.reports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL, reporter uuid NOT NULL,
    target text NOT NULL CHECK(target IN ('posts','comments')), target_id uuid NOT NULL,
    reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 500),
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','dismissed','hidden','unavailable')),
    created_at timestamptz NOT NULL DEFAULT now(), reviewer uuid, decision text, reviewed_at timestamptz,
    CHECK((status='pending' AND reviewer IS NULL AND decision IS NULL AND reviewed_at IS NULL)
       OR (status<>'pending' AND reviewer IS NOT NULL AND reviewed_at IS NOT NULL
           AND decision IS NOT NULL AND length(btrim(decision)) BETWEEN 1 AND 500)),
    FOREIGN KEY(org_id,reporter) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,reviewer) REFERENCES identity.memberships
);
CREATE UNIQUE INDEX one_pending_report ON community.reports(org_id,reporter,target,target_id) WHERE status='pending';
CREATE INDEX review_queue ON community.reports(org_id,status,created_at,id);

GRANT SELECT,INSERT ON community.reactions,community.reports,community.notifications TO dp_app;
GRANT DELETE ON community.reactions TO dp_app;
GRANT UPDATE(read_at) ON community.notifications TO dp_app;
GRANT UPDATE(status,reviewer,decision,reviewed_at) ON community.reports TO dp_app;
DO $bounds$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['reactions','reports','notifications'] LOOP
        EXECUTE format('ALTER TABLE community.%I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('ALTER TABLE community.%I FORCE ROW LEVEL SECURITY',t);
        EXECUTE format($p$CREATE POLICY in_org ON community.%I AS RESTRICTIVE TO dp_app
          USING(org_id=nullif(current_setting('community.org',true),'')::uuid)$p$,t);
    END LOOP;
END
$bounds$;
CREATE POLICY see_likes ON community.reactions FOR SELECT TO dp_app
    USING(action='like' OR user_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY my_reactions ON community.reactions TO dp_app
    USING(user_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY recipient_only ON community.notifications TO dp_app
    USING(recipient=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY publish_notice ON community.notifications FOR INSERT TO dp_app
    WITH CHECK(actor_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY submit_report ON community.reports FOR INSERT TO dp_app
    WITH CHECK(reporter=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY see_report ON community.reports FOR SELECT TO dp_app
    USING(reporter=nullif(current_setting('community.member',true),'')::uuid OR current_setting('community.admin',true)='yes');
CREATE POLICY process_report ON community.reports FOR UPDATE TO dp_app
    USING(current_setting('community.admin',true)='yes')
    WITH CHECK(reviewer=nullif(current_setting('community.member',true),'')::uuid);

-- Clearing the history and resetting the progress are independent operations.
CREATE SEQUENCE knowledge.reading_seq;
CREATE TABLE knowledge.reading (
    org_id uuid NOT NULL, user_id uuid NOT NULL, content_id uuid NOT NULL,
    opened_version integer NOT NULL CHECK(opened_version>0), opened_at timestamptz,
    visit bigint NOT NULL DEFAULT nextval('knowledge.reading_seq'), visits int NOT NULL DEFAULT 1 CHECK(visits>=0),
    version integer CHECK(version>0), paragraph_id text, fraction integer NOT NULL DEFAULT 0 CHECK(fraction BETWEEN 0 AND 10000),
    progress integer NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 10000),
    saved_at timestamptz, revision bigint NOT NULL DEFAULT nextval('knowledge.reading_seq'),
    PRIMARY KEY(org_id,user_id,content_id), FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX recent_reading ON knowledge.reading(org_id,user_id,visit DESC) WHERE opened_at IS NOT NULL;
CREATE TABLE knowledge.bot_access (
    org_id uuid NOT NULL, user_id uuid NOT NULL, scopes text[] NOT NULL,
    expires_at timestamptz NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id), FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE TABLE knowledge.bot_audit (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL, user_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('allow','revoke','search','deny')), scopes text[] NOT NULL,
    result_count int NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX bot_audit_owner ON knowledge.bot_audit(org_id,user_id,created_at DESC);
GRANT USAGE ON SEQUENCE knowledge.reading_seq TO kn_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON knowledge.reading,knowledge.bot_access TO kn_app;
GRANT SELECT,INSERT ON knowledge.bot_audit TO kn_app;
DO $private$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['reading','bot_access','bot_audit'] LOOP
        EXECUTE format('ALTER TABLE knowledge.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE knowledge.%I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format($p$CREATE POLICY owner_only ON knowledge.%I TO kn_app
          USING(org_id=nullif(current_setting('knowledge.org',true),'')::uuid AND
                user_id=nullif(current_setting('knowledge.member',true),'')::uuid)$p$,t);
    END LOOP;
END
$private$;
