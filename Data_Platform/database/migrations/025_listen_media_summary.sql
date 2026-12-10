ALTER TABLE data.content_processing_runs ADD COLUMN input_sha256 text;

CREATE FUNCTION data.listen_media_kind(content_id_arg uuid, version_arg integer)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN a.video OR observed.video THEN 'video'
        WHEN (a.image OR observed.image) AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
          AND nullif(btrim(v.snapshot->>'body_text'),'') IS NULL THEN 'image_only' END
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    CROSS JOIN LATERAL (
        SELECT bool_or(o.kind='video') AS video,
            bool_or(o.kind='image' AND coalesce(o.object_key,'') !~ '/(cover|poster)-') AS image
        FROM data.content_objects o WHERE o.content_id=c.id AND o.version=v.version
          AND o.kind IN ('image','video') AND o.status IN ('reference','pending','ready')
          AND (o.expires_at IS NULL OR o.expires_at>now())
    ) a CROSS JOIN LATERAL (
        SELECT bool_or(m->>'role'='video') AS video, bool_or(m->>'role'='image') AS image
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.snapshot->'wechat_media')='array'
            THEN v.snapshot->'wechat_media' ELSE '[]'::jsonb END) m
    ) observed WHERE c.id=content_id_arg AND c.status='active';
$$;

CREATE FUNCTION data.listen_media_objects(content_id_arg uuid, version_arg integer)
RETURNS SETOF data.content_objects LANGUAGE sql STABLE AS $$
    SELECT o.* FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='transcript' AND p.storage_allowed
    JOIN data.retention_policies origin ON origin.source_id=c.source_id AND origin.kind=o.kind AND origin.storage_allowed
    WHERE o.content_id=content_id_arg AND o.version=version_arg AND c.status='active'
        AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())
        AND (p.retention_days IS NULL OR o.created_at+make_interval(days=>p.retention_days)>now())
        AND CASE data.listen_media_kind(c.id,o.version)
            WHEN 'video' THEN o.kind='video'
            WHEN 'image_only' THEN o.kind='image' AND coalesce(o.object_key,'') !~ '/(cover|poster)-'
            ELSE false END;
$$;

CREATE FUNCTION data.summary_input(content_id_arg uuid, version_arg integer)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT nullif(concat_ws(E'\n\n',
        CASE WHEN nullif(btrim(v.snapshot->>'body_text'),'') IS NOT NULL THEN v.snapshot->>'body_text' END,
        m.transcripts),'')
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='summary' AND p.storage_allowed
    LEFT JOIN LATERAL (
        SELECT string_agg(t.transcript,E'\n\n' ORDER BY o.created_at,o.id) AS transcripts
        FROM data.listen_media_objects(c.id,v.version) o
        JOIN LATERAL (
            SELECT transcript FROM data.content_transcripts t
            WHERE t.object_id=o.id AND t.input_content_version=v.version AND t.processing_status='succeeded'
              AND nullif(btrim(t.transcript),'') IS NOT NULL ORDER BY t.processed_at DESC NULLS LAST,t.id LIMIT 1
        ) t ON true
    ) m ON true
    WHERE c.id=content_id_arg AND c.status='active' AND v.body_erased_at IS NULL
        AND data.body_visible(c.source_id,c.id,v.version)
        AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now());
$$;

CREATE FUNCTION data.summary_input_hash(content_id_arg uuid, version_arg integer)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(data.summary_input(content_id_arg,version_arg),'UTF8')),'hex');
$$;

CREATE FUNCTION data.current_summary_run(content_id_arg uuid, version_arg integer)
RETURNS SETOF data.content_processing_runs LANGUAGE sql STABLE AS $$
    SELECT r.* FROM (
        SELECT * FROM data.content_processing_runs
        WHERE content_id=content_id_arg AND input_content_version=version_arg
        ORDER BY created_at DESC,id DESC LIMIT 1
    ) r CROSS JOIN LATERAL (SELECT data.summary_input_hash(content_id_arg,version_arg) AS digest) current_input
    WHERE current_input.digest IS NOT NULL AND (
        r.processing_status<>'succeeded' OR r.input_sha256=current_input.digest OR
        r.input_sha256 IS NULL AND data.listen_media_kind(content_id_arg,version_arg) IS NULL
    );
$$;

CREATE OR REPLACE FUNCTION data.speech_text(content_id_arg uuid, version_arg integer, text_source_arg text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE text_source_arg
        WHEN 'article' THEN v.snapshot->>'body_text'
        WHEN 'summary' THEN (
            SELECT a.summary FROM data.current_summary_run(c.id,v.version) r
            JOIN data.content_summaries a ON a.run_id=r.id WHERE r.processing_status='succeeded'
        ) END
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    WHERE c.id=content_id_arg AND c.status='active' AND v.body_erased_at IS NULL
        AND data.body_visible(c.source_id,c.id,v.version);
$$;

CREATE FUNCTION data.listen_status(content_id_arg uuid, version_arg integer, model_arg text, voices_arg text[])
RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'mode', CASE WHEN NOT coalesce(p.storage_allowed,false) THEN 'unavailable'
            WHEN m.kind IS NOT NULL AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
                AND coalesce(summary.storage_allowed,false)
                AND (summary.retention_days IS NULL OR v.created_at+make_interval(days=>summary.retention_days)>now())
                THEN 'summary_fallback'
            WHEN m.kind IS NOT NULL THEN 'unavailable'
            WHEN nullif(btrim(data.speech_text(c.id,v.version,'article')),'') IS NOT NULL THEN 'article'
            ELSE 'unavailable' END,
        'fallback_reason',m.kind,
        'ready_voices',to_jsonb(a.voices),
        'fallback_ready',m.kind IS NOT NULL AND cardinality(voices_arg)>0 AND a.voices @> voices_arg
    )
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    LEFT JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='audio'
    LEFT JOIN data.retention_policies summary ON summary.source_id=c.source_id AND summary.kind='summary'
    CROSS JOIN LATERAL (SELECT data.listen_media_kind(c.id,v.version) AS kind) m
    CROSS JOIN LATERAL (
        SELECT coalesce(array_agg(s.voice ORDER BY s.voice),ARRAY[]::text[]) AS voices
        FROM data.speech_assets s JOIN data.content_objects o ON o.id=s.object_id
        WHERE m.kind IS NOT NULL AND p.storage_allowed AND s.content_id=c.id AND s.version=v.version
          AND s.model=model_arg AND s.voice=ANY(voices_arg) AND s.language='zh-CN'
          AND s.text_source='summary' AND s.narration_format='with_intro'
          AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now()) AND data.speech_asset_valid(s.id)
    ) a WHERE c.id=content_id_arg AND c.status='active';
$$;
