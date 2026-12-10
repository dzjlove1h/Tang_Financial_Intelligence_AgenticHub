ALTER TABLE data.speech_assets
    ADD COLUMN narration_format text NOT NULL DEFAULT 'plain' CHECK (narration_format IN ('plain','with_intro')),
    DROP CONSTRAINT speech_assets_content_id_version_model_voice_language_text__key,
    ADD CONSTRAINT speech_asset_dimensions UNIQUE (content_id,version,model,voice,language,text_source,narration_format);

ALTER TABLE data.speech_jobs
    ADD COLUMN narration_format text NOT NULL DEFAULT 'plain' CHECK (narration_format IN ('plain','with_intro'));

DROP INDEX data.active_speech_job;
CREATE UNIQUE INDEX active_speech_job ON data.speech_jobs
    (org_id,content_id,version,model,voice,language,text_source,narration_format,input_sha256)
    WHERE status IN ('queued','running');

CREATE FUNCTION data.speech_narration(content_id_arg uuid, version_arg integer,
    text_source_arg text, format_arg text, language_arg text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN nullif(btrim(t.body),'') IS NULL THEN NULL
        WHEN format_arg='plain' THEN t.body
        WHEN language_arg='en-US' THEN concat(
            'Source, ', CASE c.platform WHEN 'wechat' THEN 'WeChat Official Account'
                WHEN 'x' THEN 'X' WHEN 'douyin' THEN 'Douyin' WHEN 'xiaohongshu' THEN 'Xiaohongshu' ELSE c.platform END,
            '. Author, ', coalesce(nullif(btrim(c.author_name),''),'unlisted'),
            CASE WHEN stamp.published IS NULL THEN '. Collected, ' ELSE '. Published, ' END,
            to_char(coalesce(stamp.published,c.collected_at) AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD HH24:MI'),
            ' China Standard Time. Title, ', coalesce(v.snapshot->>'title',c.title),
            CASE WHEN text_source_arg='summary' THEN '. AI summary. ' ELSE '. Article. ' END, t.body)
        ELSE concat(
            '来源，', CASE c.platform WHEN 'wechat' THEN '微信公众号' WHEN 'x' THEN 'X'
                WHEN 'douyin' THEN '抖音' WHEN 'xiaohongshu' THEN '小红书' ELSE c.platform END,
            '。作者，', coalesce(nullif(btrim(c.author_name),''),'未标注'),
            CASE WHEN stamp.published IS NULL THEN '。采集时间，' ELSE '。发布时间，' END,
            to_char(coalesce(stamp.published,c.collected_at) AT TIME ZONE 'Asia/Shanghai',
                'YYYY"年"FMMM"月"FMDD"日"FMHH24"点"FMMI"分"'),
            '。标题，', coalesce(v.snapshot->>'title',c.title),
            CASE WHEN text_source_arg='summary' THEN '。AI 摘要，' ELSE '。正文，' END, t.body) END
    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=version_arg
    CROSS JOIN LATERAL (SELECT data.speech_text(c.id,v.version,text_source_arg) AS body) t
    CROSS JOIN LATERAL (SELECT CASE WHEN v.snapshot ? 'published_at' THEN (v.snapshot->>'published_at')::timestamptz
        ELSE c.published_at END AS published) stamp
    WHERE c.id=content_id_arg;
$$;

CREATE OR REPLACE FUNCTION data.speech_asset_valid(asset_id_arg uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM data.speech_assets s
        CROSS JOIN LATERAL (SELECT data.speech_narration(s.content_id,s.version,s.text_source,
            s.narration_format,s.language) AS body) t
        WHERE s.id=asset_id_arg AND nullif(btrim(t.body),'') IS NOT NULL
          AND (s.input_sha256 IS NULL OR s.input_sha256=encode(sha256(convert_to(t.body,'UTF8')),'hex'))
    );
$$;
