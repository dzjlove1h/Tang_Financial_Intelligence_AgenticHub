-- Installed by the community migrator. No changes to data, identity or dp_meta.
CREATE TABLE knowledge.folders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL, user_id uuid NOT NULL,
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 48),
    sort_order integer NOT NULL DEFAULT 0,
    revision bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id,user_id,id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships
);
CREATE UNIQUE INDEX folder_names ON knowledge.folders(org_id,user_id,lower(btrim(name)));

CREATE SEQUENCE knowledge.bookmark_revision;
CREATE TABLE knowledge.bookmarks (
    org_id uuid NOT NULL, user_id uuid NOT NULL, content_id uuid NOT NULL,
    folder_id uuid, revision bigint NOT NULL DEFAULT nextval('knowledge.bookmark_revision'),
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id,user_id,content_id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships,
    FOREIGN KEY (org_id,user_id,folder_id) REFERENCES knowledge.folders(org_id,user_id,id)
);
CREATE INDEX bookmarks_by_folder ON knowledge.bookmarks(org_id,user_id,folder_id,updated_at DESC,content_id);
CREATE INDEX bookmarks_recent ON knowledge.bookmarks(org_id,user_id,updated_at DESC,content_id);

CREATE TABLE knowledge.highlights (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL, user_id uuid NOT NULL,
    content_id uuid NOT NULL, original_version integer NOT NULL CHECK(original_version>0),
    color text NOT NULL CHECK(color IN ('yellow','green','blue','pink')),
    anchor_no integer NOT NULL DEFAULT 1 CHECK(anchor_no>0),
    revision bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id,user_id,content_id,id),
    FOREIGN KEY (org_id,user_id) REFERENCES identity.memberships
);
CREATE INDEX highlights_recent ON knowledge.highlights(org_id,user_id,updated_at DESC,id);

-- Coordinates only. Never copy the article or its context into private storage.
CREATE TABLE knowledge.anchors (
    org_id uuid NOT NULL, user_id uuid NOT NULL, content_id uuid NOT NULL, highlight_id uuid NOT NULL,
    anchor_no integer NOT NULL CHECK(anchor_no>0), version integer NOT NULL CHECK(version>0),
    reason text NOT NULL CHECK(reason IN ('initial','edit','relink')),
    segments jsonb NOT NULL CHECK(jsonb_typeof(segments)='array' AND jsonb_array_length(segments) BETWEEN 1 AND 100),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id,content_id,highlight_id,anchor_no),
    FOREIGN KEY(org_id,user_id,content_id,highlight_id) REFERENCES knowledge.highlights(org_id,user_id,content_id,id)
        ON DELETE CASCADE
);
ALTER TABLE knowledge.highlights ADD CONSTRAINT current_anchor
    FOREIGN KEY(org_id,user_id,content_id,id,anchor_no)
    REFERENCES knowledge.anchors(org_id,user_id,content_id,highlight_id,anchor_no)
    DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE knowledge.notes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), org_id uuid NOT NULL, user_id uuid NOT NULL,
    content_id uuid NOT NULL, content_version integer NOT NULL CHECK(content_version>0),
    highlight_id uuid, body text NOT NULL CHECK(length(btrim(body)) BETWEEN 1 AND 10000),
    revision bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships,
    FOREIGN KEY(org_id,user_id,content_id,highlight_id) REFERENCES knowledge.highlights(org_id,user_id,content_id,id)
);
CREATE INDEX notes_by_article ON knowledge.notes(org_id,user_id,content_id,highlight_id);
CREATE INDEX notes_recent ON knowledge.notes(org_id,user_id,updated_at DESC,id);

CREATE TABLE knowledge.operations (
    org_id uuid NOT NULL, user_id uuid NOT NULL, operation_id uuid NOT NULL,
    request_hash bytea NOT NULL, resource_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(org_id,user_id,operation_id),
    FOREIGN KEY(org_id,user_id) REFERENCES identity.memberships
);
GRANT USAGE ON SCHEMA knowledge TO kn_app;
GRANT USAGE ON SEQUENCE knowledge.bookmark_revision TO kn_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON knowledge.notes,knowledge.highlights,knowledge.folders,knowledge.bookmarks TO kn_app;
GRANT SELECT,INSERT ON knowledge.anchors,knowledge.operations TO kn_app;
DO $policies$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['folders','bookmarks','highlights','anchors','notes','operations']
    LOOP
        EXECUTE format('ALTER TABLE knowledge.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE knowledge.%I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format($p$CREATE POLICY private_rows ON knowledge.%I TO kn_app
            USING (org_id=nullif(current_setting('knowledge.org',true),'')::uuid
               AND user_id=nullif(current_setting('knowledge.member',true),'')::uuid)
            WITH CHECK (org_id=nullif(current_setting('knowledge.org',true),'')::uuid
               AND user_id=nullif(current_setting('knowledge.member',true),'')::uuid)$p$, t);
    END LOOP;
END
$policies$;
