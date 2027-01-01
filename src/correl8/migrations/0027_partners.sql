-- Sharing between firms that each run their own Correl8. docs/design/partners.md says why it is so.

-- What other firms are told this installation is called, and whether this firm shares at all. It does not until the master administrator
-- says so: no row, or `sharing` false, and nothing below can start, leave or arrive.
CREATE TABLE installation (
  one        boolean PRIMARY KEY DEFAULT true CHECK (one),
  name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
  sharing    boolean NOT NULL DEFAULT false,
  sharing_by uuid REFERENCES app_user,
  sharing_at timestamptz,
  updated_by uuid REFERENCES app_user,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (NOT sharing OR (sharing_by IS NOT NULL AND sharing_at IS NOT NULL))
);
CREATE FUNCTION sharing_allowed() RETURNS boolean LANGUAGE sql STABLE AS
  $$ SELECT coalesce((SELECT sharing FROM installation), false) $$;

-- ---------------------------------------------------------------- connections

CREATE TABLE partner (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),     -- what we call them
  their_name    text NOT NULL DEFAULT '' CHECK (length(their_name) <= 120),      -- what they call themselves
  state         text NOT NULL CHECK (state IN ('INVITED', 'WAITING', 'ACTIVE', 'PAUSED', 'ENDED')),
  we_invited    boolean NOT NULL,
  url           text NOT NULL DEFAULT '' CHECK (url = '' OR url ~ '^https://[^/?#@ ]+$'),   -- '': they call us, and we cannot call them
  public_key    bytea CHECK (length(public_key) = 32),      -- what their states are signed with, pinned when they connected
  offered_key   bytea CHECK (length(offered_key) = 32),     -- another one they sent since, until an administrator has compared it
  most          tlp CHECK (most <= 'AMBER'),                -- the strictest label we let leave for them. NULL, as it starts: nothing leaves
  -- The token by its hash, to find the connection a call belongs to. Token and secret together are sealed under the
  -- key-encryption key. Both are destroyed when the connection ends.
  token_hash    bytea UNIQUE CHECK (length(token_hash) = 32),
  sealed        bytea,
  kek_id        text,
  expires_at    timestamptz,                                -- of an invitation nobody has used yet
  created_by    uuid NOT NULL REFERENCES app_user,
  created_at    timestamptz NOT NULL DEFAULT now(),
  confirmed_by  uuid REFERENCES app_user,
  confirmed_at  timestamptz,
  ended_at      timestamptz,
  last_ok_at    timestamptz,
  last_tried_at timestamptz,
  last_problem  text NOT NULL DEFAULT '',
  -- Nothing flows before a person here has vouched for the key at the other end.
  CHECK (state NOT IN ('ACTIVE', 'PAUSED') OR (public_key IS NOT NULL AND confirmed_by IS NOT NULL AND token_hash IS NOT NULL)),
  CHECK (num_nonnulls(token_hash, sealed, kek_id) IN (0, 3)),
  CHECK ((state = 'ENDED') = (token_hash IS NULL))
);
CREATE UNIQUE INDEX partner_by_key ON partner (public_key) WHERE state <> 'ENDED';

-- The number of every call that was accepted, for as long as its time would still be: a call is good once.
CREATE TABLE partner_call (
  partner_id uuid NOT NULL REFERENCES partner,
  nonce      bytea NOT NULL CHECK (length(nonce) = 12),
  at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (partner_id, nonce)
);
CREATE INDEX ON partner_call (at);

-- ---------------------------------------------------------------- threads: one subject, as two firms see it

CREATE TABLE share_thread (
  id               uuid PRIMARY KEY,                       -- the same at both ends
  partner_id       uuid NOT NULL REFERENCES partner,
  started_by_us    boolean NOT NULL,
  profile_id       uuid REFERENCES profile,                -- ours, once somebody here has said which one it is
  title            text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
  kind             text NOT NULL CHECK (kind IN ('INDIVIDUAL', 'GROUP')),
  classification   tlp NOT NULL DEFAULT 'AMBER',           -- of what they said last
  -- What we mean to say next. It is sent only when somebody releases it.
  offered          text[] NOT NULL DEFAULT '{}',
  verdict          text CHECK (verdict IN ('ADEQUATE', 'NOT_ADEQUATE')),
  verdict_reason   text NOT NULL DEFAULT '' CHECK (length(verdict_reason) <= 4000),
  note             text NOT NULL DEFAULT '' CHECK (length(note) <= 4000),
  withdrawn_at     timestamptz,
  withdrawn_reason text NOT NULL DEFAULT '',
  closed_at        timestamptz,                            -- we do not go on with it
  closed_by        uuid REFERENCES app_user,
  closed_reason    text NOT NULL DEFAULT '',
  our_number       integer NOT NULL DEFAULT 0,
  delivered        integer NOT NULL DEFAULT 0,             -- the newest of ours that they have
  their_number     integer NOT NULL DEFAULT 0,
  attention        integer NOT NULL DEFAULT 0,             -- how much waits for a person here
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  CHECK (verdict IS DISTINCT FROM 'NOT_ADEQUATE' OR length(btrim(verdict_reason)) > 0),
  CHECK (delivered <= our_number)
);
CREATE INDEX ON share_thread (partner_id);
CREATE INDEX ON share_thread (profile_id);

-- Everything either side said, as it was signed. Numbered, whole, and never changed.
CREATE TABLE share_state (
  thread_id uuid NOT NULL REFERENCES share_thread,
  ours      boolean NOT NULL,
  number    integer NOT NULL CHECK (number > 0),
  label     tlp NOT NULL,                                  -- the strictest of what its writer says in it of their own
  body      bytea NOT NULL,                                -- the signed bytes
  sha256    bytea NOT NULL CHECK (length(sha256) = 32),
  signature bytea NOT NULL,
  signed_by bytea NOT NULL CHECK (length(signed_by) = 32), -- the public key
  at        timestamptz NOT NULL DEFAULT now(),
  made_by   uuid REFERENCES app_user,                      -- who released ours. Not sent
  PRIMARY KEY (thread_id, ours, number)
);
CREATE TRIGGER share_state_permanent BEFORE UPDATE OR DELETE ON share_state FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- Off unless it was allowed, for the firm and for each partner. No code above can send or keep a state otherwise.
CREATE FUNCTION share_state_allowed() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p partner;
BEGIN
  SELECT x.* INTO p FROM partner x JOIN share_thread t ON t.partner_id = x.id WHERE t.id = NEW.thread_id;
  IF NOT sharing_allowed() THEN
    RAISE EXCEPTION 'sharing with other firms is off' USING ERRCODE = '42501';
  ELSIF p.state <> 'ACTIVE' THEN
    RAISE EXCEPTION 'the connection with this firm is not up' USING ERRCODE = '42501';
  ELSIF NEW.ours AND (p.most IS NULL OR NEW.label > p.most) THEN
    RAISE EXCEPTION 'nothing with that label may leave for this firm' USING ERRCODE = '42501';
  ELSIF NEW.label > 'AMBER' THEN
    RAISE EXCEPTION 'TLP:AMBER+STRICT and TLP:RED are not shared between firms' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER share_state_allowed BEFORE INSERT ON share_state FOR EACH ROW EXECUTE FUNCTION share_state_allowed();

-- Pictures that came with a state, stored like every other file.
CREATE TABLE share_file (
  thread_id uuid NOT NULL REFERENCES share_thread,
  sha256    bytea NOT NULL CHECK (length(sha256) = 32),
  blob_id   uuid NOT NULL REFERENCES blob,                 -- as it came. Never shown
  shown_id  uuid REFERENCES blob,                          -- the copy the confined reader made of it
  note      text NOT NULL DEFAULT '',                      -- why there is none
  PRIMARY KEY (thread_id, sha256)
);

-- What a person here decided: on an entry of theirs, or on their objection to one of ours ('objection:' and its key).
CREATE TABLE share_decision (
  thread_id  uuid NOT NULL REFERENCES share_thread,
  key        text NOT NULL CHECK (length(key) BETWEEN 1 AND 400),
  decision   text NOT NULL CHECK (decision IN ('TAKEN', 'DENIED', 'KEPT')),
  entry      jsonb NOT NULL,                               -- as it was when it was decided
  digest     text NOT NULL,                                -- of that, so that a changed one is asked about again
  reason     text NOT NULL DEFAULT '' CHECK (length(reason) <= 2000),
  origin     text[] NOT NULL DEFAULT '{}',                 -- the key fingerprints of the firms it began with
  label      tlp NOT NULL DEFAULT 'AMBER',
  decided_by uuid NOT NULL REFERENCES app_user,
  decided_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (thread_id, key),
  CHECK (decision <> 'DENIED' OR length(btrim(reason)) > 0),
  CHECK ((decision = 'KEPT') = (key LIKE 'objection:%'))
);

-- The texts that say who told us what. What rests only on one of these came from a partner.
CREATE TABLE share_receipt (
  item_id   uuid PRIMARY KEY REFERENCES item,
  thread_id uuid NOT NULL REFERENCES share_thread,
  number    integer NOT NULL,
  origin    text[] NOT NULL CHECK (cardinality(origin) > 0),     -- the key fingerprints of the firms it began with
  label     tlp NOT NULL
);
CREATE INDEX ON share_receipt (thread_id);

-- ---------------------------------------------------------------- what a partner says never changes a profile

-- Every transaction that serves a partner sets `correl8.partner`. While it is set, nothing a profile is made of can be written,
-- whatever the code above tries.
CREATE FUNCTION partner_writes_nothing() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(current_setting('correl8.partner', true), '') <> '' THEN
    RAISE EXCEPTION 'what a partner sends cannot change %', TG_TABLE_NAME USING ERRCODE = '42501';
  END IF;
  RETURN NULL;
END $$;
DO $$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['profile', 'alias', 'account', 'item', 'claim', 'claim_item', 'event', 'event_item', 'event_participant',
                           'relationship', 'payment', 'payment_item', 'indicator', 'motivation', 'hypothesis', 'note', 'profile_access',
                           'profile_merge', 'profile_version', 'report', 'app_user', 'installation', 'share_decision', 'share_receipt'] LOOP
    IF to_regclass(t) IS NOT NULL THEN
      EXECUTE format('CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON %I
                      FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing()', t);
    END IF;
  END LOOP;
END $$;

-- A connection cannot be confirmed, widened or pointed elsewhere by what comes through it, and none comes up while this firm does not share.
CREATE FUNCTION partner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a connection is ended, never deleted' USING ERRCODE = '42501';
  END IF;
  IF NEW.state IN ('INVITED', 'WAITING', 'ACTIVE') AND NOT sharing_allowed() AND (TG_OP = 'INSERT' OR NEW.state <> OLD.state OR NEW.token_hash <> OLD.token_hash) THEN
    RAISE EXCEPTION 'sharing with other firms is off' USING ERRCODE = '42501';
  END IF;
  IF TG_OP = 'INSERT' THEN
    RETURN NEW;
  END IF;
  IF coalesce(current_setting('correl8.partner', true), '') <> '' AND (
       (NEW.most, NEW.name, NEW.confirmed_by, NEW.we_invited, NEW.token_hash) IS DISTINCT FROM (OLD.most, OLD.name, OLD.confirmed_by, OLD.we_invited, OLD.token_hash)
       OR OLD.state <> 'INVITED' AND (NEW.url, NEW.public_key, NEW.state) IS DISTINCT FROM (OLD.url, OLD.public_key, OLD.state)) THEN
    RAISE EXCEPTION 'a partner cannot change its own connection' USING ERRCODE = '42501';
  END IF;
  IF OLD.state = 'ENDED' AND NEW.state <> 'ENDED' AND NEW.token_hash IS NOT DISTINCT FROM OLD.token_hash THEN
    RAISE EXCEPTION 'a connection that ended needs a new token' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER partner_guarded BEFORE INSERT OR UPDATE OR DELETE ON partner FOR EACH ROW EXECUTE FUNCTION partner_guard();
