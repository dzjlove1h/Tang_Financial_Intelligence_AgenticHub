-- One receipt per nonempty input page, not per poll. Replaying a committed spool file
-- must not count duplicates or emit a second revision after a crash.
CREATE TABLE data.flash_receipts (
    run_id uuid NOT NULL REFERENCES data.flash_runs,
    batch_id uuid NOT NULL,
    page_offset integer NOT NULL CHECK(page_offset>=0),
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    duplicates integer NOT NULL CHECK(duplicates>=0),
    rejected integer NOT NULL CHECK(rejected>=0),
    PRIMARY KEY (batch_id,page_offset)
);
CREATE INDEX flash_receipt_runs ON data.flash_receipts(run_id,accepted_at);
CREATE INDEX flash_receipt_time ON data.flash_receipts(accepted_at);
