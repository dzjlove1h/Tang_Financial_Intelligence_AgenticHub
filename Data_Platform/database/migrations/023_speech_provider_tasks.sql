CREATE TABLE data.speech_provider_tasks (
    provider_url text NOT NULL,
    task_id uuid NOT NULL,
    job_id uuid NOT NULL REFERENCES data.speech_jobs,
    lease_id uuid NOT NULL,
    next_cleanup_at timestamptz NOT NULL DEFAULT now(),
    cleanup_attempts integer NOT NULL DEFAULT 0,
    cleanup_error text,
    cleaned_at timestamptz,
    PRIMARY KEY (provider_url,task_id)
);

CREATE INDEX pending_speech_provider_cleanup ON data.speech_provider_tasks(next_cleanup_at)
    WHERE cleaned_at IS NULL;
CREATE INDEX speech_provider_tasks_by_job ON data.speech_provider_tasks(job_id);
