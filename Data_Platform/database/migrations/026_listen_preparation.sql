ALTER TABLE data.speech_jobs ADD COLUMN background boolean NOT NULL DEFAULT false;

CREATE INDEX interactive_speech_ready ON data.speech_jobs(background,ready_at,id) WHERE status='queued';
