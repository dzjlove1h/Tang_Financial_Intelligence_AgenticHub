ALTER TABLE data.source_subscriptions
    ADD COLUMN is_following boolean NOT NULL DEFAULT true;
