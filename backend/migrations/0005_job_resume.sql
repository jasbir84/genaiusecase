-- Task 1.7: job payload and resume cursor (Req 14.5).
-- next_item = number of items already committed; a resumed job starts at this index.
-- failed_item = index of the item that raised, kept for display while status is FAILED.
ALTER TABLE jobs
    ADD COLUMN payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN next_item   integer NOT NULL DEFAULT 0 CHECK (next_item >= 0),
    ADD COLUMN failed_item integer,
    ADD COLUMN updated_at  timestamptz NOT NULL DEFAULT now();
