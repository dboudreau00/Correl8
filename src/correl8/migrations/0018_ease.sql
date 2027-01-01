-- A file added as the wrong kind can be read again as the right one, and an alert knows the item it is about.

ALTER TABLE alert ADD COLUMN item_id uuid REFERENCES item;

-- item_guard as in 0002, with one door in it. What was received never changes, and neither does where it came from. The kind of
-- an uploaded file only says how it is read, so it may be put right while nothing rests on the reading there was: before the
-- item is sealed or deleted, while no claim uses it, and only together with a new reading.
CREATE OR REPLACE FUNCTION item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  intake bytea;
  locked blob;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'items are purged, never deleted' USING ERRCODE = '42501';
  END IF;
  IF NEW.sealed_blob_id IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.sealed_blob_id IS NULL) THEN
    SELECT sha256 INTO intake FROM blob WHERE id = NEW.blob_id;
    SELECT * INTO locked FROM blob WHERE id = NEW.sealed_blob_id;
    IF locked.bucket <> 'sealed' OR locked.sha256 <> intake THEN
      RAISE EXCEPTION 'the sealed copy is not the file that was received' USING ERRCODE = '23514';
    END IF;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.blob_id <> OLD.blob_id OR NEW.created_at <> OLD.created_at OR NEW.origin <> OLD.origin THEN
      RAISE EXCEPTION 'what an item is cannot change' USING ERRCODE = '42501';
    END IF;
    IF NEW.kind <> OLD.kind AND (
         NEW.kind NOT IN ('IMAGE', 'CHAT', 'DUMP', 'FILE') OR OLD.kind NOT IN ('IMAGE', 'CHAT', 'DUMP', 'FILE')
         OR OLD.sealed_blob_id IS NOT NULL OR NEW.sealed_blob_id IS NOT NULL OR OLD.purged_at IS NOT NULL OR NEW.processing <> 'PENDING'
         OR EXISTS (SELECT 1 FROM claim_item ci JOIN claim c ON c.id = ci.claim_id WHERE ci.item_id = OLD.id AND c.withdrawn_at IS NULL)) THEN
      RAISE EXCEPTION 'what an item is cannot change' USING ERRCODE = '42501';
    END IF;
    IF OLD.sealed_blob_id IS NOT NULL THEN
      IF (NEW.sealed_blob_id, NEW.sealed_at, NEW.sealed_by, NEW.title, NEW.captured_at, NEW.acquisition)
         IS DISTINCT FROM (OLD.sealed_blob_id, OLD.sealed_at, OLD.sealed_by, OLD.title, OLD.captured_at, OLD.acquisition)
         OR NEW.source_url IS DISTINCT FROM OLD.source_url
         OR NEW.provenance_class IS DISTINCT FROM OLD.provenance_class
         OR NEW.authority IS DISTINCT FROM OLD.authority THEN
        RAISE EXCEPTION 'sealed evidence cannot be changed' USING ERRCODE = '42501';
      END IF;
      IF NEW.state NOT IN ('SEALED', 'RULED_OUT') THEN
        RAISE EXCEPTION 'sealed evidence cannot be unsealed' USING ERRCODE = '42501';
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;
