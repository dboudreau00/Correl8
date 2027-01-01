-- What group maps and comparisons need to keep that 0004 and 0005 did not foresee.

-- A suggestion has no claim yet, so it carries the label of what it was read from. With a claim, both are checked.
ALTER TABLE relationship ADD COLUMN classification tlp NOT NULL DEFAULT 'CLEAR';

-- What the reader of the file had to say about it, shown with the review.
ALTER TABLE import_batch ADD COLUMN notes jsonb NOT NULL DEFAULT '[]';
CREATE INDEX ON import_batch (profile_id);

-- The items a comparison read on both sides. A reader sees the result only while they may open every one of them.
ALTER TABLE style_comparison ADD COLUMN inputs jsonb NOT NULL DEFAULT '[]';

-- A comparison is permanent, so the item it was saved as is recorded beside it.
CREATE TABLE style_saved (
  comparison_id uuid PRIMARY KEY REFERENCES style_comparison,
  item_id       uuid NOT NULL REFERENCES item
);

-- The rule of three excerpts, as 0005 meant it. There the function asked both tables for a column only one of them has, so
-- every indicator was refused.
CREATE OR REPLACE FUNCTION indicator_has_excerpts() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  target uuid;
BEGIN
  IF TG_TABLE_NAME = 'indicator' THEN
    target := NEW.id;
  ELSE
    target := OLD.indicator_id;
  END IF;
  IF EXISTS (SELECT 1 FROM indicator WHERE id = target AND removed_at IS NULL)
     AND (SELECT count(*) FROM indicator_excerpt WHERE indicator_id = target) < 3 THEN
    RAISE EXCEPTION 'an indicator needs at least three dated excerpts' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$;
