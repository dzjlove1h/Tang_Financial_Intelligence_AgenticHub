ALTER TABLE data.retention_policies
    ADD COLUMN deepseek_summary_allowed boolean NOT NULL DEFAULT false
    CHECK (NOT deepseek_summary_allowed OR kind='summary');

-- A source may approve DeepSeek summary processing without enabling general exports.

CREATE OR REPLACE FUNCTION data.summary_material(content_id_arg uuid, version_arg integer, cloud boolean)
RETURNS TABLE(body text, images jsonb, fingerprints text[], coverage text, stage text)
LANGUAGE sql STABLE AS $$
    SELECT nullif(concat_ws(E'\n\n', b.body, media.transcript),''), media.images,
        (CASE WHEN b.body IS NULL THEN ARRAY[]::text[] ELSE
            ARRAY['body:'||encode(sha256(convert_to(b.body,'UTF8')),'hex')] END)||media.fingerprints,
        CASE WHEN media.used>0 AND (media.used<expected.total OR media.partial) THEN 'partial'
             WHEN media.used>0 THEN 'complete'
             WHEN b.body IS NOT NULL AND expected.total>0 THEN 'body_only'
             WHEN b.body IS NOT NULL THEN 'complete' END,
        CASE WHEN expected.videos>media.videos THEN 'waiting_media'
             WHEN media.transcribing THEN 'transcribing' END
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='summary' AND p.storage_allowed
    LEFT JOIN data.retention_policies bp ON bp.source_id=c.source_id AND bp.kind='body'
    LEFT JOIN data.retention_policies ip ON ip.source_id=c.source_id AND ip.kind='image'
    LEFT JOIN data.retention_policies tp ON tp.source_id=c.source_id AND tp.kind='transcript'
    CROSS JOIN LATERAL (SELECT CASE WHEN v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
        AND (NOT cloud OR (bp.storage_allowed AND (bp.export_allowed OR p.deepseek_summary_allowed)))
        THEN nullif(btrim(v.snapshot->>'body_text'),'') END AS body) b
    CROSS JOIN LATERAL (
        SELECT greatest(observed.videos,registered.videos) AS videos,
            greatest(observed.videos,registered.videos)+greatest(observed.images,registered.images) AS total
        FROM (
            SELECT count(*) FILTER (WHERE m->>'role'='video') AS videos,
                count(*) FILTER (WHERE m->>'role'='image') AS images
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.snapshot->'wechat_media')='array'
                THEN v.snapshot->'wechat_media' ELSE '[]'::jsonb END) m
        ) observed CROSS JOIN (
            SELECT count(*) FILTER (WHERE kind='video') AS videos,
                count(*) FILTER (WHERE kind='image') AS images
            FROM data.content_objects o WHERE o.content_id=c.id AND o.version=v.version
                AND o.kind IN ('image','video') AND o.status IN ('reference','pending','ready')
                AND (o.kind='video' OR coalesce(o.object_key,'') !~ '/(cover|poster)-')
        ) registered
    ) expected
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE x.used) AS used, count(*) FILTER (WHERE x.kind='video') AS videos,
            coalesce(bool_or(x.partial),false) AS partial,
            coalesce(bool_or(x.needs_video_transcript),false) AS transcribing,
            coalesce(jsonb_agg(jsonb_build_object('id',x.id,'key',x.object_key,'sha256',x.sha256,
                'ocr',x.transcript,'ocr_fingerprint',x.text_fingerprint)
                ORDER BY x.page_number NULLS LAST,x.id) FILTER (WHERE x.send_image),'[]'::jsonb) AS images,
            coalesce(array_agg(x.fingerprint ORDER BY x.id) FILTER (WHERE x.used),ARRAY[]::text[])
                ||coalesce(array_agg(x.text_fingerprint ORDER BY x.id) FILTER
                    (WHERE x.send_image AND x.text_fingerprint IS NOT NULL),ARRAY[]::text[]) AS fingerprints,
            string_agg(CASE WHEN x.kind='video' THEN '视频转写'||E'\n' ELSE '图片识别'||E'\n' END||x.transcript,
                E'\n\n' ORDER BY x.page_number NULLS LAST,x.id) FILTER (WHERE x.transcript IS NOT NULL AND NOT x.send_image) AS transcript
        FROM (
            SELECT o.*, substring(o.object_key FROM '/image-([0-9]{1,8})$')::integer AS page_number, mt.transcript, ready.send_image, alternate.fingerprint AS text_fingerprint,
                (o.kind='video' AND tp.storage_allowed AND (NOT cloud OR tp.export_allowed OR p.deepseek_summary_allowed)
                    AND (tp.retention_days IS NULL OR o.created_at+make_interval(days=>tp.retention_days)>now())
                    AND coalesce(mt.processing_status,'queued') IN ('queued','running')) AS needs_video_transcript,
                ready.send_image OR mt.transcript IS NOT NULL AS used,
                mt.processing_status='failed' AND mt.transcript IS NOT NULL AS partial,
                CASE WHEN ready.send_image THEN 'image:'||o.id::text||':'||o.sha256
                     ELSE alternate.fingerprint END AS fingerprint
            FROM data.summary_objects(c.id,v.version) o
            CROSS JOIN LATERAL (SELECT coalesce(cloud AND o.kind='image' AND (ip.export_allowed OR p.deepseek_summary_allowed) AND o.sha256 IS NOT NULL
                AND o.media_type IN ('image/jpeg','image/png','image/gif','image/webp'),false) AS eligible) picture
            CROSS JOIN LATERAL (SELECT picture.eligible AND o.id IN (
                SELECT i.id FROM data.summary_objects(c.id,v.version) i WHERE i.kind='image' AND i.sha256 IS NOT NULL
                    AND i.media_type IN ('image/jpeg','image/png','image/gif','image/webp') ORDER BY substring(i.object_key FROM '/image-([0-9]{1,8})$')::integer NULLS LAST,i.id LIMIT 8
                ) AS send_image) ready
            LEFT JOIN LATERAL (
                SELECT t.processing_status, CASE WHEN t.processing_status<>'revoked'
                    THEN nullif(btrim(t.transcript),'') END AS transcript
                FROM data.content_transcripts t WHERE t.object_id=o.id AND t.input_content_version=v.version
                    AND tp.storage_allowed AND (NOT cloud OR tp.export_allowed OR p.deepseek_summary_allowed)
                    AND (tp.retention_days IS NULL OR o.created_at+make_interval(days=>tp.retention_days)>now())
                ORDER BY (t.transcript IS NOT NULL AND t.processing_status<>'revoked') DESC,t.created_at DESC,t.id DESC LIMIT 1
            ) mt ON true
            CROSS JOIN LATERAL (SELECT CASE WHEN mt.transcript IS NOT NULL THEN 'transcript:'||o.id::text||':'||
                encode(sha256(convert_to(mt.transcript,'UTF8')),'hex') END AS fingerprint) alternate
        ) x
    ) media
    WHERE c.id=content_id_arg AND c.status='active' AND (NOT cloud OR p.export_allowed OR p.deepseek_summary_allowed)
        AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now());
$$;

CREATE OR REPLACE FUNCTION data.summary_candidate(content_id_arg uuid, version_arg integer)
RETURNS TABLE(digest text, cloud boolean, stage text) LANGUAGE sql STABLE AS $$
    SELECT data.summary_digest(material.fingerprints), true, material.stage
    FROM data.summary_material(content_id_arg,version_arg,true) material
    WHERE cardinality(material.fingerprints)>0;
$$;

CREATE OR REPLACE FUNCTION data.summary_view(content_id_arg uuid, version_arg integer)
RETURNS TABLE(published_id uuid, generation_id uuid, processing_status text, generation_status text,
    stage text, coverage text, can_generate boolean)
LANGUAGE sql STABLE AS $$
    WITH cloud_input AS MATERIALIZED (SELECT * FROM data.summary_material(content_id_arg,version_arg,true))
    SELECT published.id,generation.id,coalesce(CASE WHEN published.id IS NOT NULL THEN 'succeeded' END,
            generation.processing_status,'unprocessed'),generation.processing_status,
        cloud_input.stage,published.coverage,coalesce(cardinality(cloud_input.fingerprints)>0,false)
    FROM (SELECT 1) anchor LEFT JOIN cloud_input ON true
    LEFT JOIN LATERAL (
        SELECT r.id,s.coverage
        FROM data.content_processing_runs r JOIN data.content_summaries s ON s.run_id=r.id
        WHERE r.content_id=content_id_arg AND r.input_content_version=version_arg
            AND r.model_name='deepseek-flash' AND s.input_fingerprints <@ cloud_input.fingerprints
        ORDER BY coalesce(s.published_at,r.processed_at,r.created_at) DESC,r.id LIMIT 1
    ) published ON true
    LEFT JOIN LATERAL (
        SELECT r.id,r.processing_status FROM data.content_processing_runs r
        WHERE r.content_id=content_id_arg AND r.input_content_version=version_arg
            AND r.model_name='deepseek-flash' AND cardinality(cloud_input.fingerprints)>0
        ORDER BY r.created_at DESC,r.id LIMIT 1
    ) generation ON true;
$$;

CREATE OR REPLACE FUNCTION data.enqueue_summary() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    candidate record;
BEGIN
    IF nullif(btrim(NEW.snapshot->>'body_text'),'') IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT * INTO candidate FROM data.summary_candidate(NEW.content_id,NEW.version);
    IF candidate.digest IS NOT NULL AND data.listen_media_kind(NEW.content_id,NEW.version) IS NULL THEN
        INSERT INTO data.content_processing_runs(content_id,input_content_version,model_name,prompt_version,
            processing_status,input_sha256)
        VALUES(NEW.content_id,NEW.version,'deepseek-flash','finance-zh-multimedia-v1',
            'queued',candidate.digest) ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;

UPDATE data.content_processing_runs
SET processing_status='revoked',lease_id=NULL,lease_until=NULL,error_message='summary_model_retired'
WHERE model_name<>'deepseek-flash' AND processing_status IN ('queued','running');
