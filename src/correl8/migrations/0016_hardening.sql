-- Sign-in limits that an outsider cannot turn on the person they name, and the key of a stored file held as firmly as the file.

-- Wrong sign-ins, for one account from one address. address '' is the account from everywhere. The account is the hash of
-- what was typed as the email, whether there is such an account or not: the limits must not give away which exist, and
-- people type passwords into the wrong box.
CREATE TABLE sign_in_failure (
  account      bytea NOT NULL CHECK (length(account) = 32),
  address      text NOT NULL,
  failures     integer NOT NULL DEFAULT 0,
  turned_away  integer NOT NULL DEFAULT 0,      -- tries during the lock. Only the first is written to the ledger
  locked_until timestamptz,
  last_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (account, address)
);
CREATE INDEX ON sign_in_failure (last_at);

-- What a stored file is includes the key that opens it: with another key in its place a locked file is as good as gone.
-- rotate_blob_key is the one way to change that, and only the owner of the tables can call it.
CREATE OR REPLACE FUNCTION blob_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'blob rows are permanent' USING ERRCODE = '42501';
  END IF;
  IF (NEW.id, NEW.sha256, NEW.blake3, NEW.size, NEW.bucket, NEW.object_key, NEW.created_at, NEW.media_type)
     IS DISTINCT FROM (OLD.id, OLD.sha256, OLD.blake3, OLD.size, OLD.bucket, OLD.object_key, OLD.created_at, OLD.media_type)
     OR NEW.version_id IS DISTINCT FROM OLD.version_id OR NEW.filename IS DISTINCT FROM OLD.filename
     OR NEW.created_by IS DISTINCT FROM OLD.created_by THEN
    RAISE EXCEPTION 'what a stored file is cannot change' USING ERRCODE = '42501';
  END IF;
  IF (NEW.wrapped_key, NEW.kek_id) IS DISTINCT FROM (OLD.wrapped_key, OLD.kek_id)
     AND (current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = TG_RELID)
          OR coalesce(current_setting('correl8.rotating', true), '') <> OLD.id::text) THEN
    RAISE EXCEPTION 'the key of a stored file only changes in a key rotation' USING ERRCODE = '42501';
  END IF;
  IF OLD.locked_until IS NOT NULL AND (NEW.locked_until IS NULL OR NEW.locked_until < OLD.locked_until) THEN
    RAISE EXCEPTION 'a lock is only ever lengthened' USING ERRCODE = '42501';
  END IF;
  IF OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
    RAISE EXCEPTION 'a deletion on record stays there' USING ERRCODE = '42501';
  END IF;
  IF NEW.deleted_at IS NOT NULL AND OLD.bucket <> 'possibles' AND OLD.locked_until > now() THEN
    RAISE EXCEPTION 'a locked file cannot be deleted before %', OLD.locked_until USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION rotate_blob_key(p_blob uuid, p_wrapped bytea, p_kek text) RETURNS void
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
  old_kek text;
BEGIN
  SELECT kek_id INTO old_kek FROM blob WHERE id = p_blob FOR NO KEY UPDATE;
  IF old_kek IS NULL THEN
    RAISE EXCEPTION 'there is no such file' USING ERRCODE = '23503';
  END IF;
  PERFORM set_config('correl8.rotating', p_blob::text, true);
  UPDATE blob SET wrapped_key = p_wrapped, kek_id = p_kek WHERE id = p_blob;
  PERFORM set_config('correl8.rotating', '', true);
  PERFORM ledger_append(NULL, 'system', 'FILE_KEY_ROTATED', 'blob', p_blob, NULL,
                        jsonb_build_object('from_key', old_kek, 'to_key', p_kek));
END $$;
REVOKE EXECUTE ON FUNCTION rotate_blob_key(uuid, bytea, text) FROM PUBLIC;
