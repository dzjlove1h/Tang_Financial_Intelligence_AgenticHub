-- Existing discussions remain organization-wide. Group access is always live.
CREATE TABLE community.groups (
    org_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (name=btrim(name) AND length(name) BETWEEN 1 AND 48),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision>0),
    created_by uuid NOT NULL, operation_id uuid NOT NULL, fingerprint bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), archived_at timestamptz,
    PRIMARY KEY(org_id,id), UNIQUE(org_id,created_by,operation_id),
    FOREIGN KEY(org_id,created_by) REFERENCES identity.memberships
);
CREATE UNIQUE INDEX group_name ON community.groups(org_id,lower(name)) WHERE archived_at IS NULL;
CREATE TABLE community.group_members (
    org_id uuid NOT NULL, group_id uuid NOT NULL, user_id uuid NOT NULL,
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,group_id,user_id),
    FOREIGN KEY(org_id,group_id) REFERENCES community.groups,
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX groups_by_member ON community.group_members(org_id,user_id,group_id);
CREATE TABLE community.group_events (
    org_id uuid NOT NULL, group_id uuid NOT NULL, actor_id uuid NOT NULL,
    revision bigint NOT NULL, action text NOT NULL, subject_id uuid,
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((action IN ('created','renamed','archived') AND subject_id IS NULL)
        OR (action IN ('added','removed','left') AND subject_id IS NOT NULL)),
    FOREIGN KEY(org_id,actor_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,subject_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,group_id) REFERENCES community.groups
);
CREATE INDEX group_history ON community.group_events(org_id,group_id,seq DESC);

GRANT SELECT,INSERT ON community.groups,community.group_members,community.group_events TO dp_app;
GRANT UPDATE(name,revision,archived_at) ON community.groups TO dp_app;
GRANT DELETE ON community.group_members TO dp_app;
DO $groups$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['groups','group_members','group_events'] LOOP
        EXECUTE format('ALTER TABLE community.%I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('ALTER TABLE community.%I FORCE ROW LEVEL SECURITY',t);
        EXECUTE format($p$CREATE POLICY group_org ON community.%I AS RESTRICTIVE TO dp_app
            USING(org_id=nullif(current_setting('community.org',true),'')::uuid)$p$,t);
        EXECUTE format($p$CREATE POLICY group_admin ON community.%I TO dp_app
            USING(current_setting('community.admin',true)='yes')$p$,t);
    END LOOP;
END
$groups$;
CREATE POLICY own_membership ON community.group_members FOR SELECT TO dp_app
    USING(user_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY leave_membership ON community.group_members FOR DELETE TO dp_app
    USING(user_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY log_leave ON community.group_events FOR INSERT TO dp_app
    WITH CHECK(action='left' AND actor_id=subject_id AND actor_id=nullif(current_setting('community.member',true),'')::uuid);
CREATE POLICY member_group ON community.groups FOR SELECT TO dp_app
    USING(EXISTS (SELECT 1 FROM community.group_members m WHERE m.org_id=groups.org_id AND m.group_id=groups.id
        AND m.user_id=nullif(current_setting('community.member',true),'')::uuid));
CREATE POLICY leave_revision ON community.groups FOR UPDATE TO dp_app
    USING(archived_at IS NULL AND EXISTS (SELECT 1 FROM community.group_members m
        WHERE m.org_id=groups.org_id AND m.group_id=groups.id
        AND m.user_id=nullif(current_setting('community.member',true),'')::uuid));
CREATE FUNCTION community.guard_group_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.archived_at IS NOT NULL OR NEW.revision<>OLD.revision+1 OR
       (current_setting('community.admin',true) IS DISTINCT FROM 'yes' AND
        (NEW.name<>OLD.name OR NEW.archived_at IS NOT NULL)) THEN
        RAISE EXCEPTION 'Invalid group change' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER group_change BEFORE UPDATE ON community.groups
    FOR EACH ROW EXECUTE FUNCTION community.guard_group_change();

ALTER TABLE community.posts ADD COLUMN group_id uuid,
    ADD FOREIGN KEY(org_id,group_id) REFERENCES community.groups;
ALTER TABLE community.comments ADD COLUMN group_id uuid,
    ADD FOREIGN KEY(org_id,group_id) REFERENCES community.groups;
CREATE INDEX posts_in_group ON community.posts(org_id,group_id,created_at DESC,id DESC)
    WHERE group_id IS NOT NULL AND status='published';
CREATE INDEX comments_in_group ON community.comments(org_id,group_id,thread_id)
    WHERE group_id IS NOT NULL;

-- Restrictive policies intersect with 002/003, including owner, recipient and admin policies.
-- Administrators do not inherit group read access. No cached permission list is accepted.
DO $bounds$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['posts','comments'] LOOP
        EXECUTE format($p$CREATE POLICY audience ON community.%I AS RESTRICTIVE TO dp_app
           USING(group_id IS NULL OR group_id IN
             (SELECT m.group_id FROM community.group_members m JOIN community.groups g
                ON g.org_id=m.org_id AND g.id=m.group_id
              WHERE m.user_id=nullif(current_setting('community.member',true),'')::uuid AND g.archived_at IS NULL))$p$,t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['reactions','reports','notifications'] LOOP
        EXECUTE format($p$CREATE POLICY target_scope ON community.%I AS RESTRICTIVE TO dp_app USING(
            target='articles' OR (target='posts' AND target_id IN (SELECT id FROM community.posts))
            OR (target='comments' AND target_id IN (SELECT id FROM community.comments)))$p$,t);
    END LOOP;
END
$bounds$;
CREATE POLICY thread_scope ON community.threads AS RESTRICTIVE TO dp_app
    USING(post_id IS NULL OR post_id IN (SELECT id FROM community.posts));
CREATE POLICY image_scope ON community.media AS RESTRICTIVE TO dp_app
    USING(post_id IN (SELECT id FROM community.posts));
CREATE POLICY citation_scope ON community.citations AS RESTRICTIVE TO dp_app
    USING(post_id IN (SELECT id FROM community.posts) OR comment_id IN (SELECT id FROM community.comments));
CREATE POLICY event_scope ON community.events AS RESTRICTIVE TO dp_app
    USING((target_kind='posts' AND target_id IN (SELECT id FROM community.posts)) OR
          (target_kind='comments' AND target_id IN (SELECT id FROM community.comments)));

-- Article comments can be narrower than the article. All descendants keep their root's scope.
CREATE FUNCTION community.guard_discussion_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected uuid;
BEGIN
    IF TG_TABLE_NAME='comments' THEN
        IF NEW.parent_id IS NOT NULL THEN
            SELECT group_id INTO STRICT expected FROM community.comments
             WHERE org_id=NEW.org_id AND id=NEW.parent_id AND thread_id=NEW.thread_id;
        ELSE
            SELECT p.group_id INTO expected FROM community.threads t JOIN community.posts p
              ON (p.org_id,p.id)=(t.org_id,t.post_id)
              WHERE t.org_id=NEW.org_id AND t.id=NEW.thread_id;
            IF NOT FOUND THEN
                PERFORM 1 FROM community.threads WHERE org_id=NEW.org_id AND id=NEW.thread_id AND content_id IS NOT NULL;
                IF FOUND THEN RETURN NEW; END IF;
                RAISE EXCEPTION 'Missing thread' USING ERRCODE='23514';
            END IF;
        END IF;
        IF NEW.group_id IS DISTINCT FROM expected THEN
            RAISE EXCEPTION 'Invalid reply audience' USING ERRCODE='23514';
        END IF;
    ELSE
        SELECT group_id INTO STRICT expected FROM community.posts
           WHERE org_id=NEW.org_id AND id=NEW.quoted_post_id;
        IF expected IS NOT NULL AND NOT EXISTS (SELECT 1 FROM community.posts
            WHERE org_id=NEW.org_id AND id=NEW.post_id AND group_id=expected) THEN
            RAISE EXCEPTION 'Invalid quote audience' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER comment_scope BEFORE INSERT ON community.comments
    FOR EACH ROW EXECUTE FUNCTION community.guard_discussion_scope();
CREATE TRIGGER quote_scope BEFORE INSERT ON community.citations
    FOR EACH ROW WHEN (NEW.quoted_post_id IS NOT NULL) EXECUTE FUNCTION community.guard_discussion_scope();
