-- The audit round: a master administrator, the key that signs what leaves, the record of ledger exports, browsers an account
-- has signed in from, and the small counters that keep the log from being flooded. docs/design/audit.md says why.

-- ---------------------------------------------------------------- the master administrator

-- A flag, not a role. On an installation that already has people, the administrator who has been there longest answers for it.
ALTER TABLE app_user ADD COLUMN is_master boolean NOT NULL DEFAULT false;
ALTER TABLE app_user ADD CONSTRAINT master_is_administrator CHECK (NOT is_master OR role = 'ADMIN');
UPDATE app_user SET is_master = true
 WHERE id = (SELECT id FROM app_user WHERE role = 'ADMIN' AND is_active ORDER BY created_at, id LIMIT 1);

-- Only the owner of the tables grants or removes the flag, which is the command line with the owner's password and never the
-- running service. The one exception is the first master of all, made with the first account. The last active master stays.
CREATE FUNCTION master_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  owner boolean := (SELECT r.rolsuper OR r.oid = c.relowner FROM pg_roles r, pg_class c
                     WHERE r.rolname = current_user AND c.oid = TG_RELID);
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.is_master AND NOT owner AND EXISTS (SELECT 1 FROM app_user WHERE is_master) THEN
      RAISE EXCEPTION 'a master administrator is made from the command line' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.is_master IS DISTINCT FROM OLD.is_master AND NOT owner THEN
    RAISE EXCEPTION 'the master administrator is changed from the command line' USING ERRCODE = '42501';
  END IF;
  IF OLD.is_master AND OLD.is_active AND (TG_OP = 'DELETE' OR NOT (NEW.is_master AND NEW.is_active)) THEN
    PERFORM pg_advisory_xact_lock(824004);
    IF NOT EXISTS (SELECT 1 FROM app_user WHERE is_master AND is_active AND id <> OLD.id) THEN
      RAISE EXCEPTION 'the last active master administrator stays' USING ERRCODE = '42501';
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER master_guarded BEFORE INSERT OR UPDATE OR DELETE ON app_user FOR EACH ROW EXECUTE FUNCTION master_guard();

-- ---------------------------------------------------------------- the signing key

-- Ed25519. The private half is sealed under the key-encryption key. Public halves are kept for good, so that a file signed
-- years ago still verifies. One key at a time is in use.
CREATE TABLE signing_key (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  public_key  bytea NOT NULL UNIQUE CHECK (length(public_key) = 32),
  sealed      bytea NOT NULL,
  kek_id      text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  retired_at  timestamptz
);
CREATE UNIQUE INDEX signing_key_in_use ON signing_key ((true)) WHERE retired_at IS NULL;

CREATE FUNCTION signing_key_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'signing keys are kept for good' USING ERRCODE = '42501';
  END IF;
  IF (NEW.id, NEW.public_key, NEW.created_at) IS DISTINCT FROM (OLD.id, OLD.public_key, OLD.created_at)
     OR (OLD.retired_at IS NOT NULL AND NEW.retired_at IS DISTINCT FROM OLD.retired_at) THEN
    RAISE EXCEPTION 'what a signing key is cannot change' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER signing_key_kept BEFORE UPDATE OR DELETE ON signing_key FOR EACH ROW EXECUTE FUNCTION signing_key_guard();

-- ---------------------------------------------------------------- ledger exports

-- What was handed over: which rows, to be compared with the file somebody holds by its hash. The file itself is not kept.
CREATE TABLE ledger_export (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  made_by      uuid REFERENCES app_user,
  made_by_name text NOT NULL,
  made_at      timestamptz NOT NULL DEFAULT now(),
  filters      jsonb NOT NULL DEFAULT '{}',
  first_seq    bigint,
  last_seq     bigint,
  row_count    bigint NOT NULL,
  complete     boolean NOT NULL,          -- an unbroken run of rows, which alone shows that none is missing
  filename     text NOT NULL,
  sha256       bytea NOT NULL CHECK (length(sha256) = 32),
  size         bigint NOT NULL,
  fingerprint  text NOT NULL              -- of the key that signed it
);
CREATE INDEX ON ledger_export (made_at DESC);
CREATE TRIGGER ledger_export_permanent BEFORE UPDATE OR DELETE ON ledger_export FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- ---------------------------------------------------------------- sign-in

-- A browser an account has signed in from, by the hash of a cookie that opens nothing. Wrong tries from such a browser are
-- counted apart from everybody else's, so a stranger who knows an email cannot keep its owner out.
CREATE TABLE known_device (
  token_hash   bytea NOT NULL CHECK (length(token_hash) = 32),
  user_id      uuid NOT NULL REFERENCES app_user ON DELETE CASCADE,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (token_hash, user_id)
);
CREATE INDEX ON known_device (user_id);

-- ---------------------------------------------------------------- limits and the watcher

-- "Once in ten minutes" and "at most so many a minute", for rows that a person could otherwise write without end.
CREATE TABLE audit_mark (
  key bytea PRIMARY KEY,
  at  timestamptz NOT NULL DEFAULT now(),
  n   integer NOT NULL DEFAULT 1
);
CREATE INDEX ON audit_mark (at);

-- How far the worker has read the ledger for alerts, and the day of the last digest.
CREATE TABLE audit_cursor (
  name text PRIMARY KEY,
  seq  bigint NOT NULL DEFAULT 0,
  at   timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- finding rows

CREATE INDEX ledger_by_actor ON ledger (actor_id, seq DESC);
CREATE INDEX ledger_by_action ON ledger (action, seq DESC);
