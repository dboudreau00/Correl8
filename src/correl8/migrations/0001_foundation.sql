-- Phase 0: accounts, the ledger, stored files, policy, jobs.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Same levels and order as NocTORnal, so a label means the same thing in both.
CREATE TYPE tlp AS ENUM ('CLEAR', 'GREEN', 'AMBER', 'AMBER_STRICT', 'RED');
CREATE TYPE confidence AS ENUM ('LOW', 'MODERATE', 'HIGH');

CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% rows are permanent: % refused', TG_TABLE_NAME, TG_OP USING ERRCODE = '42501';
END $$;

-- ---------------------------------------------------------------- accounts

CREATE TABLE app_user (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email           text NOT NULL,
  name            text NOT NULL,
  password_hash   text NOT NULL,
  must_change_password boolean NOT NULL DEFAULT true,
  totp_secret     bytea NOT NULL,           -- sealed under the key-encryption key
  totp_last_step  bigint NOT NULL DEFAULT 0,
  role            text NOT NULL CHECK (role IN ('VIEWER', 'ANALYST', 'REVIEWER', 'ADMIN')),
  clearance       tlp NOT NULL DEFAULT 'AMBER',
  -- Restricted profile sections this person may open.
  sections        text[] NOT NULL DEFAULT '{}'
                  CHECK (sections <@ ARRAY['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY']),
  is_active       boolean NOT NULL DEFAULT true,
  failed_logins   integer NOT NULL DEFAULT 0,
  locked_until    timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX app_user_email ON app_user (lower(email));

CREATE TABLE recovery_code (
  id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id   uuid NOT NULL REFERENCES app_user ON DELETE CASCADE,
  code_hash bytea NOT NULL,
  used_at   timestamptz
);
CREATE INDEX ON recovery_code (user_id);

CREATE TABLE session (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES app_user ON DELETE CASCADE,
  token_hash   bytea NOT NULL UNIQUE,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  mfa_at       timestamptz NOT NULL DEFAULT now(),
  revoked_at   timestamptz
);
CREATE INDEX ON session (user_id);

-- ---------------------------------------------------------------- ledger

CREATE TABLE ledger (
  seq         bigint PRIMARY KEY,
  at          timestamptz NOT NULL,
  actor_id    uuid,
  actor_name  text NOT NULL,
  action      text NOT NULL,
  object_type text,
  object_id   uuid,
  profile_id  uuid,
  detail      jsonb NOT NULL DEFAULT '{}',
  prev_hash   bytea NOT NULL,
  hash        bytea NOT NULL
);
CREATE INDEX ON ledger (profile_id, seq DESC);
CREATE INDEX ON ledger (object_id, seq DESC);
CREATE TRIGGER ledger_permanent BEFORE UPDATE OR DELETE ON ledger FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE TRIGGER ledger_kept BEFORE TRUNCATE ON ledger FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();

-- What the hash covers, as one unambiguous string.
CREATE FUNCTION ledger_payload(l ledger) RETURNS text LANGUAGE sql STABLE AS $$
  SELECT jsonb_build_array(
    l.seq, to_char(l.at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), l.actor_id, l.actor_name,
    l.action, l.object_type, l.object_id, l.profile_id, l.detail)::text
$$;

-- The only way a row is written. One writer at a time, so the chain cannot fork.
CREATE FUNCTION ledger_append(p_actor uuid, p_name text, p_action text, p_type text, p_object uuid,
                              p_profile uuid, p_detail jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  l ledger;
BEGIN
  PERFORM pg_advisory_xact_lock(824001);
  SELECT x.seq + 1, x.hash INTO l.seq, l.prev_hash FROM ledger x ORDER BY x.seq DESC LIMIT 1;
  IF l.seq IS NULL THEN
    l.seq := 1;
    l.prev_hash := '\x00'::bytea;
  END IF;
  l.at := clock_timestamp();
  l.actor_id := p_actor;
  l.actor_name := p_name;
  l.action := p_action;
  l.object_type := p_type;
  l.object_id := p_object;
  l.profile_id := p_profile;
  l.detail := coalesce(p_detail, '{}'::jsonb);
  l.hash := sha256(l.prev_hash || convert_to(ledger_payload(l), 'UTF8'));
  INSERT INTO ledger SELECT l.*;
  RETURN l.seq;
END $$;

-- A copy of the chain's head, also written to locked storage. It is what shows
-- that the end of the ledger was cut off or the whole chain was rebuilt.
CREATE TABLE ledger_anchor (
  seq        bigint PRIMARY KEY,
  hash       bytea NOT NULL,
  object_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER anchor_permanent BEFORE UPDATE OR DELETE ON ledger_anchor FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- ---------------------------------------------------------------- stored files

CREATE TABLE blob (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  sha256       bytea NOT NULL CHECK (length(sha256) = 32),   -- of the original bytes
  blake3       bytea NOT NULL CHECK (length(blake3) = 32),
  size         bigint NOT NULL,
  media_type   text NOT NULL,
  filename     text,
  bucket       text NOT NULL CHECK (bucket IN ('possibles', 'sealed', 'reports')),
  object_key   text NOT NULL UNIQUE,
  version_id   text,
  locked_until timestamptz,
  wrapped_key  bytea NOT NULL,
  kek_id       text NOT NULL,
  created_by   uuid REFERENCES app_user,
  created_at   timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz,
  CHECK (bucket = 'possibles' OR locked_until IS NOT NULL)
);
CREATE INDEX ON blob (sha256);

CREATE FUNCTION blob_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'blob rows are permanent' USING ERRCODE = '42501';
  END IF;
  IF (NEW.sha256, NEW.blake3, NEW.size, NEW.bucket, NEW.object_key, NEW.created_at)
     IS DISTINCT FROM (OLD.sha256, OLD.blake3, OLD.size, OLD.bucket, OLD.object_key, OLD.created_at)
     OR NEW.version_id IS DISTINCT FROM OLD.version_id THEN
    RAISE EXCEPTION 'what a stored file is cannot change' USING ERRCODE = '42501';
  END IF;
  IF OLD.locked_until IS NOT NULL AND (NEW.locked_until IS NULL OR NEW.locked_until < OLD.locked_until) THEN
    RAISE EXCEPTION 'a lock is only ever lengthened' USING ERRCODE = '42501';
  END IF;
  IF NEW.deleted_at IS NOT NULL AND OLD.bucket <> 'possibles' AND OLD.locked_until > now() THEN
    RAISE EXCEPTION 'a locked file cannot be deleted before %', OLD.locked_until USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER blob_guarded BEFORE UPDATE OR DELETE ON blob FOR EACH ROW EXECUTE FUNCTION blob_guard();

-- ---------------------------------------------------------------- policy, declarations, jobs

CREATE TABLE policy_version (
  id           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  version      text NOT NULL,
  sha256       bytea NOT NULL UNIQUE,
  content      jsonb NOT NULL,
  activated_at timestamptz NOT NULL DEFAULT now(),
  activated_by uuid REFERENCES app_user
);
CREATE TRIGGER policy_permanent BEFORE UPDATE OR DELETE ON policy_version FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- What a person has stated about this deployment. Images and files are refused
-- until the prohibited-content policy and the person responsible are on record.
CREATE TABLE declaration (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  key         text NOT NULL CHECK (key IN ('PROHIBITED_CONTENT_POLICY', 'RESPONSIBLE_PERSON', 'LAWFUL_BASIS')),
  value       text NOT NULL CHECK (length(btrim(value)) >= 3),
  declared_by uuid NOT NULL REFERENCES app_user,
  declared_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE job (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind        text NOT NULL,
  payload     jsonb NOT NULL DEFAULT '{}',
  state       text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED')),
  attempts    integer NOT NULL DEFAULT 0,
  error       text,
  profile_id  uuid,
  created_by  uuid REFERENCES app_user,
  created_at  timestamptz NOT NULL DEFAULT now(),
  started_at  timestamptz,
  finished_at timestamptz
);
CREATE INDEX job_queue ON job (created_at) WHERE state = 'QUEUED';
