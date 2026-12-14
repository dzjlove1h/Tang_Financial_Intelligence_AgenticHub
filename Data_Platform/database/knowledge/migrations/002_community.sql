-- One immutable discussion root per article or post in each organization.
CREATE TABLE community.posts (
    org_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(), author_id uuid NOT NULL,
    nickname text NOT NULL, kind text NOT NULL CHECK(kind IN ('original','quote_article','quote_highlight','quote_post','ai_report')),
    body text, status text NOT NULL DEFAULT 'published' CHECK(status IN ('published','withdrawn','deleted','hidden')),
    created_at timestamptz NOT NULL DEFAULT now(), removed_at timestamptz,
    PRIMARY KEY(org_id,id), FOREIGN KEY(org_id,author_id) REFERENCES identity.memberships,
    CHECK ((status='published' AND body IS NOT NULL AND length(btrim(body)) BETWEEN 1 AND 5000 AND removed_at IS NULL)
        OR (status<>'published' AND body IS NULL AND removed_at IS NOT NULL))
);
CREATE INDEX posts_recent ON community.posts(org_id,created_at DESC,id DESC) WHERE status='published';
CREATE INDEX posts_by_author ON community.posts(org_id,author_id,created_at DESC,id DESC);
CREATE TABLE community.media (
    org_id uuid NOT NULL, post_id uuid NOT NULL, image bytea NOT NULL CHECK(octet_length(image) BETWEEN 1 AND 1500000),
    PRIMARY KEY(org_id,post_id), FOREIGN KEY(org_id,post_id) REFERENCES community.posts
);
CREATE TABLE community.threads (
    org_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
    content_id uuid, post_id uuid, PRIMARY KEY(org_id,id),
    UNIQUE(org_id,content_id), UNIQUE(org_id,post_id),
    CHECK(num_nonnulls(content_id,post_id)=1), FOREIGN KEY(org_id,post_id) REFERENCES community.posts
);
CREATE TABLE community.comments (
    org_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(), thread_id uuid NOT NULL,
    parent_id uuid, author_id uuid NOT NULL, nickname text NOT NULL, content_version int CHECK(content_version>0),
    kind text NOT NULL CHECK(kind IN ('text','selection')), body text,
    status text NOT NULL DEFAULT 'published' CHECK(status IN ('published','withdrawn','deleted','hidden')),
    created_at timestamptz NOT NULL DEFAULT now(), removed_at timestamptz,
    PRIMARY KEY(org_id,id), UNIQUE(org_id,thread_id,id),
    FOREIGN KEY(org_id,author_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,thread_id) REFERENCES community.threads,
    FOREIGN KEY(org_id,thread_id,parent_id) REFERENCES community.comments(org_id,thread_id,id),
    CHECK(parent_id<>id AND (kind='text' OR (parent_id IS NULL AND content_version IS NOT NULL))),
    CHECK ((status='published' AND body IS NOT NULL AND length(btrim(body)) BETWEEN 1 AND 5000 AND removed_at IS NULL)
        OR (status<>'published' AND body IS NULL AND removed_at IS NOT NULL))
);
CREATE INDEX comments_in_thread ON community.comments(org_id,thread_id,created_at,id);
CREATE INDEX comments_by_parent ON community.comments(org_id,thread_id,parent_id);
CREATE INDEX comments_by_author ON community.comments(org_id,author_id,created_at DESC,id DESC);
-- Exactly one authoritative snapshot. Article text lives only in data.reference_grants.
-- An immutable source post is its own snapshot. No recursively quoted content is copied.
CREATE TABLE community.citations (
    org_id uuid NOT NULL, post_id uuid, comment_id uuid, grant_id uuid UNIQUE,
    content_id uuid, version int CHECK(version>0), quoted_post_id uuid,
    detached_at timestamptz, id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    UNIQUE(org_id,post_id), UNIQUE(org_id,comment_id),
    FOREIGN KEY(org_id,post_id) REFERENCES community.posts,
    FOREIGN KEY(org_id,comment_id) REFERENCES community.comments,
    FOREIGN KEY(org_id,quoted_post_id) REFERENCES community.posts,
    CHECK(num_nonnulls(post_id,comment_id)=1),
    CHECK((grant_id IS NOT NULL AND content_id IS NOT NULL AND version IS NOT NULL AND quoted_post_id IS NULL)
       OR (quoted_post_id IS NOT NULL AND post_id IS NOT NULL AND post_id<>quoted_post_id AND
           grant_id IS NULL AND content_id IS NULL AND version IS NULL))
);
CREATE INDEX citations_from_post ON community.citations(org_id,quoted_post_id) WHERE quoted_post_id IS NOT NULL;
CREATE INDEX citations_from_article ON community.citations(org_id,content_id,version) WHERE content_id IS NOT NULL;
CREATE TABLE community.operations (
    org_id uuid NOT NULL, author_id uuid NOT NULL, operation_id uuid NOT NULL, fingerprint bytea NOT NULL,
    result_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,author_id,operation_id), FOREIGN KEY(org_id,author_id) REFERENCES identity.memberships
);
CREATE TABLE community.events (
    org_id uuid NOT NULL, id uuid PRIMARY KEY DEFAULT gen_random_uuid(), actor_id uuid NOT NULL,
    target_kind text NOT NULL CHECK(target_kind IN ('posts','comments')), target_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('published','withdrawn','deleted','hidden','detached')),
    created_at timestamptz NOT NULL DEFAULT now(), FOREIGN KEY(org_id,actor_id) REFERENCES identity.memberships
);
CREATE INDEX events_for_target ON community.events(org_id,target_kind,target_id,created_at);
GRANT USAGE ON SCHEMA community TO dp_app;
GRANT SELECT,INSERT ON ALL TABLES IN SCHEMA community TO dp_app;
GRANT UPDATE(body,status,removed_at) ON community.posts,community.comments TO dp_app;
GRANT UPDATE(detached_at) ON community.citations TO dp_app;
GRANT DELETE ON community.media TO dp_app;
DO $scope$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['posts','media','threads','comments','citations','operations','events']
    LOOP
        EXECUTE format('ALTER TABLE community.%I ENABLE ROW LEVEL SECURITY',tab);
        EXECUTE format('ALTER TABLE community.%I FORCE ROW LEVEL SECURITY',tab);
        EXECUTE format($pol$CREATE POLICY organization_rows ON community.%I TO dp_app
            USING (org_id=nullif(current_setting('community.org',true),'')::uuid)
            WITH CHECK (org_id=nullif(current_setting('community.org',true),'')::uuid)$pol$,tab);
    END LOOP;
END
$scope$;
CREATE POLICY own_operations ON community.operations AS RESTRICTIVE TO dp_app
    USING(author_id=nullif(current_setting('community.member',true),'')::uuid)
    WITH CHECK(author_id=nullif(current_setting('community.member',true),'')::uuid);
