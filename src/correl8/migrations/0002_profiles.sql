-- Phase 1: profiles, identifiers, material, workspace.

CREATE TABLE profile (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind           text NOT NULL CHECK (kind IN ('INDIVIDUAL', 'GROUP')),
  display_name   text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 200),
  -- Rule 5: nobody is profiled without a stated reason.
  subject_basis  text NOT NULL CHECK (length(btrim(subject_basis)) >= 10),
  status         text NOT NULL DEFAULT 'ACTIVE'
                 CHECK (status IN ('ACTIVE', 'DORMANT', 'ARRESTED', 'RETIRED', 'UNKNOWN')),
  work_state     text NOT NULL DEFAULT 'DRAFT'
                 CHECK (work_state IN ('DRAFT', 'WORKING', 'IN_REVIEW', 'COMPLETE', 'REOPENED')),
  summary        text NOT NULL DEFAULT '',
  roles          text[] NOT NULL DEFAULT '{}',
  languages      text[] NOT NULL DEFAULT '{}',
  tags           text[] NOT NULL DEFAULT '{}',
  classification tlp NOT NULL DEFAULT 'AMBER',
  visibility     text NOT NULL DEFAULT 'TEAM' CHECK (visibility IN ('TEAM', 'RESTRICTED')),
  owner_id       uuid NOT NULL REFERENCES app_user,
  avatar_item_id uuid,
  first_seen     date,
  last_seen      date,
  accounts_reviewed_at timestamptz,
  accounts_reviewed_by uuid REFERENCES app_user,
  merged_into_id uuid REFERENCES profile,
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  search         tsvector GENERATED ALWAYS AS (
                   to_tsvector('simple', coalesce(display_name, '') || ' ' || coalesce(summary, ''))) STORED
);
CREATE INDEX ON profile USING gin (search);
CREATE INDEX ON profile USING gin (display_name gin_trgm_ops);
CREATE INDEX ON profile USING gin (tags);

CREATE TABLE profile_access (
  profile_id uuid NOT NULL REFERENCES profile ON DELETE CASCADE,
  user_id    uuid NOT NULL REFERENCES app_user ON DELETE CASCADE,
  can_write  boolean NOT NULL DEFAULT false,
  granted_by uuid NOT NULL REFERENCES app_user,
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, user_id)
);

CREATE TABLE alias (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,
  value      text NOT NULL CHECK (length(btrim(value)) BETWEEN 1 AND 200),
  norm       text NOT NULL,
  note       text NOT NULL DEFAULT '',
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (profile_id, norm)
);
CREATE INDEX ON alias (norm);
CREATE INDEX ON alias USING gin (norm gin_trgm_ops);

CREATE TABLE account (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,
  type       text NOT NULL,              -- an identifier type from noctornal_ontology
  platform   text NOT NULL DEFAULT '',
  value      text NOT NULL,              -- as observed
  norm       text NOT NULL,              -- as compared
  strong     boolean NOT NULL,
  control    text NOT NULL DEFAULT 'OBSERVED' CHECK (control IN ('CLAIMED', 'OBSERVED', 'CONFIRMED')),
  first_seen date,
  last_seen  date,
  note       text NOT NULL DEFAULT '',
  item_id    uuid,
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (profile_id, type, norm)
);
CREATE INDEX ON account (type, norm);

-- ---------------------------------------------------------------- material

CREATE TABLE item (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id       uuid NOT NULL REFERENCES profile,
  parent_id        uuid REFERENCES item,
  kind             text NOT NULL CHECK (kind IN ('IMAGE', 'LINK', 'CHAT', 'DUMP', 'DUMP_MATCH', 'FILE', 'TEXT', 'ANALYSIS')),
  state            text NOT NULL DEFAULT 'POSSIBLE' CHECK (state IN ('POSSIBLE', 'LINKED', 'SEALED', 'RULED_OUT')),
  title            text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 300),
  description      text NOT NULL DEFAULT '',
  blob_id          uuid NOT NULL REFERENCES blob,
  sealed_blob_id   uuid REFERENCES blob,
  sealed_at        timestamptz,
  sealed_by        uuid REFERENCES app_user,
  display_blob_id  uuid REFERENCES blob,       -- a re-encoded copy that is safe to show
  source_url       text,
  -- How it was obtained. A chat also says on what footing (docs/PROJECT-MAP.md, L4).
  acquisition      text NOT NULL DEFAULT 'MANUAL_UPLOAD'
                   CHECK (acquisition IN ('MANUAL_UPLOAD', 'PASTED', 'LINK_CAPTURE', 'EXTRACTED', 'GENERATED')),
  provenance_class text CHECK (provenance_class IN ('PARTY', 'OPEN_GROUP', 'SEIZED', 'DISCLOSED', 'LEAKED', 'THIRD_PARTY', 'UNKNOWN')),
  authority        text,
  captured_at      timestamptz NOT NULL DEFAULT now(),
  occurred_at      timestamptz,
  -- Items sharing an origin count as one source.
  origin_group     uuid NOT NULL,
  -- Where it came from. Our own output never supports a claim (rule 6).
  origin           text NOT NULL DEFAULT 'EXTERNAL' CHECK (origin IN ('EXTERNAL', 'ANALYSIS_STYLE', 'CORREL8_EXPORT')),
  relevance        confidence,                 -- is this about this actor?
  relevance_reason text NOT NULL DEFAULT '',
  text_body        text NOT NULL DEFAULT '',
  simhash          bigint,
  written_by_subject boolean NOT NULL DEFAULT false,
  derived          jsonb NOT NULL DEFAULT '{}',
  processing       text NOT NULL DEFAULT 'PENDING' CHECK (processing IN ('PENDING', 'DONE', 'FAILED')),
  classification   tlp NOT NULL DEFAULT 'AMBER',
  pinned           boolean NOT NULL DEFAULT false,
  retention_until  timestamptz,
  retention_reason text,
  purged_at        timestamptz,
  integrity_failed_at timestamptz,             -- the stored file stopped matching its hash
  created_by       uuid NOT NULL REFERENCES app_user,
  created_at       timestamptz NOT NULL DEFAULT now(),
  search           tsvector GENERATED ALWAYS AS (
                     to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(description, '') || ' '
                                 || left(coalesce(text_body, ''), 200000))) STORED,
  CHECK (kind <> 'CHAT' OR provenance_class IS NOT NULL),
  CHECK (provenance_class IS NULL OR provenance_class NOT IN ('SEIZED', 'DISCLOSED') OR length(btrim(coalesce(authority, ''))) > 0),
  CHECK (state NOT IN ('LINKED', 'SEALED') OR (relevance IS NOT NULL AND length(btrim(relevance_reason)) > 0)),
  CHECK (state <> 'RULED_OUT' OR length(btrim(relevance_reason)) > 0),
  CHECK (state <> 'SEALED' OR sealed_blob_id IS NOT NULL)
);
CREATE INDEX ON item (profile_id, state);
CREATE INDEX ON item (parent_id);
CREATE INDEX ON item USING gin (search);
CREATE INDEX ON item (retention_until) WHERE purged_at IS NULL AND state IN ('POSSIBLE', 'RULED_OUT');

ALTER TABLE profile ADD FOREIGN KEY (avatar_item_id) REFERENCES item;
ALTER TABLE account ADD FOREIGN KEY (item_id) REFERENCES item;

-- Rules 3 and 4. Sealing fixes what the evidence is. Whether it concerns this
-- actor can still be withdrawn, which rules it out and leaves the sealed copy.
CREATE FUNCTION item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
    IF NEW.blob_id <> OLD.blob_id OR NEW.kind <> OLD.kind OR NEW.created_at <> OLD.created_at
       OR NEW.origin <> OLD.origin THEN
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
CREATE TRIGGER item_guarded BEFORE INSERT OR UPDATE OR DELETE ON item FOR EACH ROW EXECUTE FUNCTION item_guard();

-- Identifiers found inside an item, before anyone says whose they are.
CREATE TABLE item_identifier (
  item_id uuid NOT NULL REFERENCES item,
  type    text NOT NULL,
  value   text NOT NULL,
  norm    text NOT NULL,
  strong  boolean NOT NULL,
  PRIMARY KEY (item_id, type, norm)
);
CREATE INDEX ON item_identifier (type, norm);

-- ---------------------------------------------------------------- workspace

CREATE TABLE note (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,
  body       text NOT NULL CHECK (length(btrim(body)) > 0),
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE INDEX ON note (profile_id);

CREATE TABLE task (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id  uuid NOT NULL REFERENCES profile,
  title       text NOT NULL CHECK (length(btrim(title)) > 0),
  due         date,
  assignee_id uuid REFERENCES app_user,
  done_at     timestamptz,
  created_by  uuid NOT NULL REFERENCES app_user,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON task (profile_id);

CREATE TABLE saved_view (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id   uuid NOT NULL REFERENCES app_user,
  name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
  params     jsonb NOT NULL,
  shared     boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE alert (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES app_user,
  profile_id uuid REFERENCES profile,
  kind       text NOT NULL,
  message    text NOT NULL,
  dedupe     text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  read_at    timestamptz
);
CREATE INDEX ON alert (user_id, created_at DESC);
CREATE UNIQUE INDEX alert_once ON alert (user_id, dedupe) WHERE read_at IS NULL;

-- A merge records every row it moved, so it can be undone exactly.
CREATE TABLE profile_merge (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  winner_id   uuid NOT NULL REFERENCES profile,
  loser_id    uuid NOT NULL REFERENCES profile,
  reason      text NOT NULL CHECK (length(btrim(reason)) > 0),
  moved       jsonb NOT NULL,
  merged_by   uuid NOT NULL REFERENCES app_user,
  merged_at   timestamptz NOT NULL DEFAULT now(),
  reversed_by uuid REFERENCES app_user,
  reversed_at timestamptz,
  CHECK (winner_id <> loser_id)
);

-- For the parked integrations. Empty until one is built.
CREATE TABLE external_ref (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id  uuid REFERENCES profile,
  item_id     uuid REFERENCES item,
  system      text NOT NULL CHECK (system IN ('NOCTORNAL', 'OPENCTI')),
  case_ref    text,
  object_ref  text NOT NULL,
  last_synced timestamptz,
  UNIQUE NULLS NOT DISTINCT (system, case_ref, object_ref)
);
