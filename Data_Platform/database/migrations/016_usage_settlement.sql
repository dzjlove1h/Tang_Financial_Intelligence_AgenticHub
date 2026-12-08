ALTER TABLE data.provider_usage_records
    ADD COLUMN billing_reference text,
    ADD COLUMN reconciled_at timestamptz,
    ADD CONSTRAINT usage_reconciliation_complete CHECK (
        (billing_reference IS NULL AND reconciled_at IS NULL)
        OR (billing_reference IS NOT NULL AND length(trim(billing_reference)) BETWEEN 1 AND 500
            AND reconciled_at IS NOT NULL AND is_billable IS NOT NULL)
    );
