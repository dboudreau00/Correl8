-- Accounts on forums. docs/design/forums.md says why it is so. Whoever runs a forum can change a user ID, a name, a date or a post, so
-- what is kept is what the forum showed, on which day and in which evidence, and never that it is somebody's.

-- One account on one forum, as far as a person here thinks that it is one.
CREATE TABLE forum_account (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id     uuid NOT NULL REFERENCES profile,
  forum          text NOT NULL CHECK (length(btrim(forum)) BETWEEN 1 AND 100),
  forum_norm     text NOT NULL CHECK (forum_norm <> ''),        -- as compared: two forums never share a user ID
  note           text NOT NULL DEFAULT '',
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  removed_at     timestamptz
);
CREATE INDEX ON forum_account (profile_id);
CREATE INDEX ON forum_account (forum_norm);

-- What the forum showed at one moment. Never changed: a slip is taken back with a reason, and written again.
CREATE TABLE forum_sighting (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id     uuid NOT NULL REFERENCES forum_account,
  seen_at        timestamptz NOT NULL,
  precision      text NOT NULL DEFAULT 'DAY' CHECK (precision IN ('TIME', 'DAY')),
  uid            text NOT NULL DEFAULT '',                       -- as shown
  uid_norm       text NOT NULL DEFAULT '',
  handle         text NOT NULL DEFAULT '',
  handle_norm    text NOT NULL DEFAULT '',
  url            text NOT NULL DEFAULT '',                       -- of the page that showed it
  status         text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'BANNED', 'DELETED', 'GONE', 'UNKNOWN')),
  rank           text NOT NULL DEFAULT '',
  posts          integer CHECK (posts >= 0),
  joined_on      date,                                           -- as the forum says
  key_fpr        text NOT NULL DEFAULT '',                       -- of the PGP key the page shows
  note           text NOT NULL DEFAULT '',
  item_id        uuid REFERENCES item,                           -- the evidence. Without an accepted one it counts for nothing
  classification tlp NOT NULL DEFAULT 'AMBER',
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  removed_at     timestamptz,
  removed_by     uuid REFERENCES app_user,
  removed_reason text NOT NULL DEFAULT '',
  CHECK (uid <> '' OR handle <> '' OR url <> ''),
  CHECK ((uid = '') = (uid_norm = '') AND (handle = '') = (handle_norm = '')),
  CHECK ((removed_at IS NULL) = (removed_reason = ''))
);
CREATE INDEX ON forum_sighting (account_id, seen_at);
CREATE INDEX ON forum_sighting (uid_norm) WHERE uid_norm <> '';
CREATE INDEX ON forum_sighting (handle_norm) WHERE handle_norm <> '';
CREATE INDEX ON forum_sighting (item_id);

-- Why two sightings that differ are still one account. What the forum controls cannot carry more than a low grade, whoever writes the row.
CREATE TABLE forum_link (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id  uuid NOT NULL REFERENCES forum_account,
  before_id   uuid NOT NULL REFERENCES forum_sighting,
  after_id    uuid NOT NULL REFERENCES forum_sighting,
  basis       text[] NOT NULL CHECK (cardinality(basis) > 0 AND basis <@ ARRAY['SIGNED_KEY', 'WALLET', 'CONTACT', 'PROVIDER', 'SEIZED',
                'CAPTURES', 'JOINED', 'POSTS', 'KEY_SHOWN', 'STYLE', 'STAFF']),
  confidence  text NOT NULL CHECK (confidence IN ('LOW', 'MODERATE', 'HIGH')),
  reason      text NOT NULL CHECK (length(btrim(reason)) > 0),
  created_by  uuid NOT NULL REFERENCES app_user,
  created_at  timestamptz NOT NULL DEFAULT now(),
  removed_at  timestamptz,
  CHECK (before_id <> after_id),
  CONSTRAINT only_what_a_forum_cannot_forge_lifts_a_grade CHECK (confidence = 'LOW' OR basis && ARRAY['SIGNED_KEY', 'WALLET', 'CONTACT', 'PROVIDER', 'SEIZED'])
);
CREATE UNIQUE INDEX ON forum_link (before_id, after_id) WHERE removed_at IS NULL;
CREATE INDEX ON forum_link (account_id);

-- What is known of a forum's own staff, such as that they sell changes. Read under its label.
CREATE TABLE forum_remark (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  forum          text NOT NULL,
  forum_norm     text NOT NULL CHECK (forum_norm <> ''),
  reason         text NOT NULL CHECK (length(btrim(reason)) > 0),
  classification tlp NOT NULL,
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  removed_at     timestamptz,
  removed_by     uuid REFERENCES app_user
);
CREATE INDEX ON forum_remark (forum_norm);

-- Whether what a saved link points to was still there. Asked for by a person each time.
CREATE TABLE link_check (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  item_id    uuid NOT NULL REFERENCES item,
  at         timestamptz NOT NULL DEFAULT now(),
  result     text NOT NULL CHECK (result IN ('THERE', 'CHANGED', 'GONE', 'ANSWERS', 'NO_ANSWER')),
  by_person  boolean NOT NULL,                                   -- false: Correl8 asked the address, and knows only how it answered
  status     integer,
  note       text NOT NULL DEFAULT '',
  checked_by uuid NOT NULL REFERENCES app_user,
  CHECK (by_person = (result IN ('THERE', 'CHANGED', 'GONE')))
);
CREATE INDEX ON link_check (item_id, at);
CREATE TRIGGER link_check_permanent BEFORE UPDATE ON link_check FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- Taken off a page, never out of the record, and never reworded.
CREATE FUNCTION forum_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  was jsonb; now_ jsonb; may text[];
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'what a forum showed is taken back, never deleted' USING ERRCODE = '42501';
  END IF;
  was := to_jsonb(OLD); now_ := to_jsonb(NEW);
  may := CASE TG_TABLE_NAME
           WHEN 'forum_account' THEN ARRAY['profile_id', 'note', 'updated_at', 'removed_at']
           WHEN 'forum_sighting' THEN ARRAY['classification', 'item_id', 'removed_at', 'removed_by', 'removed_reason']
           ELSE ARRAY['removed_at', 'removed_by'] END;
  IF (now_ - may) IS DISTINCT FROM (was - may) THEN
    RAISE EXCEPTION 'what a forum showed stays as it was written' USING ERRCODE = '42501';
  ELSIF was ->> 'removed_at' IS NOT NULL AND now_ -> 'removed_at' IS DISTINCT FROM was -> 'removed_at' THEN
    RAISE EXCEPTION 'that it was taken back stays as it is' USING ERRCODE = '42501';
  ELSIF TG_TABLE_NAME = 'forum_sighting' AND now_ -> 'item_id' IS DISTINCT FROM was -> 'item_id' AND now_ ->> 'item_id' IS NOT NULL THEN
    RAISE EXCEPTION 'a sighting keeps the evidence it was written from, or has none' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER forum_guarded BEFORE UPDATE OR DELETE ON forum_account FOR EACH ROW EXECUTE FUNCTION forum_guard();
CREATE TRIGGER forum_guarded BEFORE UPDATE OR DELETE ON forum_sighting FOR EACH ROW EXECUTE FUNCTION forum_guard();
CREATE TRIGGER forum_guarded BEFORE UPDATE OR DELETE ON forum_link FOR EACH ROW EXECUTE FUNCTION forum_guard();
CREATE TRIGGER forum_guarded BEFORE UPDATE OR DELETE ON forum_remark FOR EACH ROW EXECUTE FUNCTION forum_guard();

-- Rule 6 here too, and both ends of a link are sightings of its own account.
CREATE FUNCTION forum_sighting_rests() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM item WHERE id = NEW.item_id AND origin = 'CORREL8_EXPORT') THEN
    RAISE EXCEPTION 'material exported by Correl8 cannot show what a forum showed' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER forum_sighting_rests BEFORE INSERT ON forum_sighting FOR EACH ROW EXECUTE FUNCTION forum_sighting_rests();
CREATE FUNCTION forum_link_own() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT count(*) FROM forum_sighting WHERE id IN (NEW.before_id, NEW.after_id) AND account_id = NEW.account_id) <> 2 THEN
    RAISE EXCEPTION 'a link joins two sightings of one account' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER forum_link_own BEFORE INSERT ON forum_link FOR EACH ROW EXECUTE FUNCTION forum_link_own();

-- Nothing a partner sends writes here (0027, 0028).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['forum_account', 'forum_sighting', 'forum_link', 'forum_remark', 'link_check'] LOOP
    EXECUTE format('CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON %I FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing()', t);
  END LOOP;
END $$;

-- A user ID was compared without its forum, so 4242 on one forum was 4242 on every other, and a profile could hold it only once.
UPDATE account SET norm = lower(regexp_replace(btrim(platform), '\s+', ' ', 'g')) || ' ' || norm WHERE type = 'FORUM_UID' AND btrim(platform) <> '';

-- Labels of what a finished version holds (0014, 0025).
CREATE OR REPLACE VIEW labelled (id, classification) AS
  SELECT id, classification FROM claim
  UNION ALL SELECT id, classification FROM item
  UNION ALL SELECT id, classification FROM event
  UNION ALL SELECT id, classification FROM relationship
  UNION ALL SELECT id, classification FROM profile
  UNION ALL SELECT a.id, i.classification FROM account a JOIN item i ON i.id = a.item_id
  UNION ALL SELECT id, classification FROM payment
  UNION ALL SELECT id, classification FROM forum_sighting;
ALTER VIEW labelled SET (security_invoker = true);

CREATE OR REPLACE FUNCTION version_ids(content jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 5000 AS $$
  SELECT ARRAY(SELECT DISTINCT i #>> '{}' FROM (
                 SELECT jsonb_path_query(content, '$.claims[*].id') AS i
                 UNION ALL SELECT jsonb_path_query(content, '$.claims[*].items[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.relationships[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.indicators[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.motivations[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.exhibits[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.fingerprints[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.comparisons[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.events[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.hypotheses[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.accounts[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.payments[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.forums[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.forums[*].sightings[*].id')) x
               WHERE jsonb_typeof(i) = 'string')
$$;
REINDEX INDEX version_holds_id;
