-- Phase 3: chats, dumps, relationships, group-map import.

CREATE TABLE chat_message (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  item_id   uuid NOT NULL REFERENCES item,
  seq       integer NOT NULL,
  speaker   text NOT NULL,
  speaker_key text NOT NULL,       -- the durable id where the platform gives one, else the name
  sent_at   timestamptz,
  body      text NOT NULL,         -- as captured
  clean     text NOT NULL,         -- without quotes, signatures, links and code
  reply_to  integer,
  UNIQUE (item_id, seq)
);
CREATE INDEX ON chat_message (item_id, speaker_key);

CREATE TABLE chat_speaker (
  item_id       uuid NOT NULL REFERENCES item,
  speaker_key   text NOT NULL,
  speaker       text NOT NULL,
  profile_id    uuid REFERENCES profile,   -- who an analyst says this is
  incidental    boolean NOT NULL DEFAULT false,
  message_count integer NOT NULL,
  first_at      timestamptz,
  last_at       timestamptz,
  PRIMARY KEY (item_id, speaker_key)
);
CREATE INDEX ON chat_speaker (profile_id);

CREATE TABLE relationship (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id   uuid REFERENCES profile,
  source_name text NOT NULL,
  target_id   uuid REFERENCES profile,
  target_name text NOT NULL,
  type        text NOT NULL,              -- NocTORnal's edge names
  role        text NOT NULL DEFAULT '',
  sign        smallint NOT NULL CHECK (sign IN (-1, 0, 1)),
  valid_from  date,
  valid_to    date,
  suggested   boolean NOT NULL DEFAULT false,   -- found by a machine, drawn dashed
  explanation text NOT NULL DEFAULT '',
  claim_id    uuid REFERENCES claim,
  import_id   uuid,
  removed_at  timestamptz,
  created_by  uuid NOT NULL REFERENCES app_user,
  created_at  timestamptz NOT NULL DEFAULT now(),
  -- A person nobody has profiled stays a name on somebody else's page.
  CHECK (source_id IS NOT NULL OR target_id IS NOT NULL),
  CHECK (source_id IS NULL OR source_id <> target_id),
  CHECK (NOT suggested OR length(btrim(explanation)) > 0),
  CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);
CREATE INDEX ON relationship (source_id);
CREATE INDEX ON relationship (target_id);

CREATE TABLE import_batch (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,     -- the page it was started from
  source     text NOT NULL CHECK (source IN ('ROSTER', 'STAFF_LIST', 'CHAT', 'CONTACT_BLOCK', 'STIX')),
  item_id    uuid NOT NULL REFERENCES item,
  state      text NOT NULL DEFAULT 'REVIEW' CHECK (state IN ('REVIEW', 'APPLIED', 'DISCARDED')),
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  decided_at timestamptz
);
ALTER TABLE relationship ADD FOREIGN KEY (import_id) REFERENCES import_batch;

CREATE TABLE import_row (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  batch_id     uuid NOT NULL REFERENCES import_batch ON DELETE CASCADE,
  seq          integer NOT NULL,
  row_kind     text NOT NULL CHECK (row_kind IN ('PARTY', 'TIE')),
  key          text NOT NULL,               -- names the party inside this batch
  name         text NOT NULL DEFAULT '',
  party_kind   text CHECK (party_kind IN ('INDIVIDUAL', 'GROUP')),
  identifiers  jsonb NOT NULL DEFAULT '[]',
  tie_source   text,
  tie_target   text,
  tie_type     text,
  tie_role     text NOT NULL DEFAULT '',
  valid_from   date,
  valid_to     date,
  evidence     text NOT NULL DEFAULT '',
  match_id     uuid REFERENCES profile,     -- the best existing match, if any
  match_reason text,
  decision     text CHECK (decision IN ('NEW', 'MATCH', 'NAME_ONLY', 'ACCEPT', 'IGNORE')),
  decided_id   uuid REFERENCES profile
);
CREATE INDEX ON import_row (batch_id, seq);
