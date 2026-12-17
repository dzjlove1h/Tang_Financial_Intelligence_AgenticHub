-- A public note carries only coordinates. Never accept excerpt or context fields.
CREATE FUNCTION community.note_coordinates(parts jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
    SELECT CASE WHEN jsonb_typeof(parts) = 'array' THEN
        jsonb_array_length(parts) BETWEEN 1 AND 100 AND
        NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(parts) AS s(part)
            WHERE NOT CASE WHEN jsonb_typeof(part) = 'object' THEN
                part ?& ARRAY['paragraph_id','start','end']
                AND part - ARRAY['paragraph_id','start','end'] = '{}'::jsonb
                AND jsonb_typeof(part->'paragraph_id') = 'string'
                AND part->>'paragraph_id' ~ '^p[1-9][0-9]{0,8}$'
                AND jsonb_typeof(part->'start') = 'number'
                AND jsonb_typeof(part->'end') = 'number'
                AND part->>'start' ~ '^[0-9]{1,10}$'
                AND part->>'end' ~ '^[0-9]{1,10}$'
                AND part->'start' < part->'end'
                AND part->'end' <= '2147483647'::jsonb
            ELSE false END
        )
    ELSE false END
$$;

ALTER TABLE community.comments
    DROP CONSTRAINT comments_kind_check,
    ADD CONSTRAINT comments_kind_check CHECK (kind IN ('text','selection','note')),
    ADD COLUMN segments jsonb,
    ADD COLUMN edited_at timestamptz,
    ADD CONSTRAINT comments_note_scope CHECK (kind <> 'note' OR group_id IS NULL),
    ADD CONSTRAINT comments_segments_check CHECK (segments IS NULL OR
        (kind='note' AND status='published' AND community.note_coordinates(segments)));

GRANT UPDATE(segments, edited_at, content_version) ON community.comments TO dp_app;
CREATE INDEX published_notes_by_thread ON community.comments(org_id,thread_id,created_at DESC,id DESC)
    WHERE kind='note' AND status='published';

-- One-way link, private to the author. No foreign key across the two roles.
ALTER TABLE knowledge.notes ADD COLUMN public_id uuid;
