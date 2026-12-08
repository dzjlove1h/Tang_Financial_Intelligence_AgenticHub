ALTER TABLE data.sources ADD COLUMN display_label text,
    ADD COLUMN category text NOT NULL DEFAULT '其他',
    ADD COLUMN tags text[] NOT NULL DEFAULT '{}';
UPDATE data.sources s SET display_label=a.display_name FROM data.source_accounts a WHERE a.id=s.account_id;
