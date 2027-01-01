-- Evidence: work that waits for a reader or a store that is away, bytes that go only after the record says so, and words
-- known when they come back with other spacing.

ALTER TABLE job
  ADD COLUMN not_before timestamptz NOT NULL DEFAULT now(),
  ADD COLUMN waits integer NOT NULL DEFAULT 0;

-- deleted_at is the record, committed first. removed_at says that storage has let the bytes go.
ALTER TABLE blob
  ADD COLUMN removed_at timestamptz,
  ADD CONSTRAINT bytes_go_after_the_record CHECK (removed_at IS NULL OR deleted_at IS NOT NULL);
UPDATE blob SET removed_at = deleted_at WHERE deleted_at IS NOT NULL;
CREATE INDEX blob_to_remove ON blob (deleted_at) WHERE deleted_at IS NOT NULL AND removed_at IS NULL;

-- The hash of an item's words without their case, spacing and punctuation.
ALTER TABLE item ADD COLUMN text_key bytea;
CREATE INDEX item_text_key ON item (text_key) WHERE text_key IS NOT NULL;
