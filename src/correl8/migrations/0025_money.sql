-- Whose an identifier is, payments between identifiers, and the techniques a claim is about.

-- A file's hash is anybody's who has the file, so it never ties two actors (identifiers.HASHES).
UPDATE account SET strong = false WHERE strong AND type IN ('HASH_SHA256', 'HASH_SHA1', 'HASH_MD5');
UPDATE item_identifier SET strong = false WHERE strong AND type IN ('HASH_SHA256', 'HASH_SHA1', 'HASH_MD5');

-- An identifier on a profile may belong to somebody the actor only dealt with. Everything that counts, links or names by an
-- identifier asks for a strong one, so one that is not the actor's own can never be strong, whoever writes the row.
ALTER TABLE account
  ADD COLUMN held_by text NOT NULL DEFAULT 'ACTOR' CHECK (held_by IN ('ACTOR', 'EXCHANGE', 'MIXER', 'PAYMENT_SERVICE', 'PERSON', 'OTHER')),
  ADD COLUMN holder  text NOT NULL DEFAULT '' CHECK (length(holder) <= 200),       -- their name, '' while it is not known
  ADD COLUMN cluster text NOT NULL DEFAULT '' CHECK (length(cluster) <= 80),       -- a label somebody gave to a set of them
  ADD CONSTRAINT strong_means_their_own CHECK (NOT strong OR held_by = 'ACTOR'),
  ADD CONSTRAINT only_others_are_named CHECK (held_by <> 'ACTOR' OR holder = '');

-- Value that moved. The ends are identifiers and not profiles: who holds them is looked up when it is read, for that reader.
CREATE TABLE payment (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id     uuid NOT NULL REFERENCES profile,     -- the page it was recorded on, whose material it rests on
  from_type      text,
  from_value     text,
  from_norm      text,
  to_type        text,
  to_value       text,
  to_norm        text,
  amount         numeric CHECK (amount > 0),           -- null: not known
  asset          text NOT NULL DEFAULT '' CHECK (length(asset) <= 40),
  chain          text NOT NULL DEFAULT '' CHECK (length(chain) <= 40),
  txid           text,
  txid_norm      text,
  paid_at        timestamptz,
  precision      text NOT NULL DEFAULT 'TIME' CHECK (precision IN ('TIME', 'DAY')),
  note           text NOT NULL DEFAULT '',
  classification tlp NOT NULL DEFAULT 'AMBER',
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  removed_at     timestamptz,
  CHECK (num_nonnulls(from_type, from_value, from_norm) IN (0, 3)),
  CHECK (num_nonnulls(to_type, to_value, to_norm) IN (0, 3)),
  CHECK (num_nonnulls(txid, txid_norm) IN (0, 2)),
  CHECK (from_type IS NOT NULL OR to_type IS NOT NULL),
  CHECK (from_type IS NULL OR to_type IS NULL OR (from_type, from_norm) <> (to_type, to_norm)),
  CHECK (amount IS NULL OR asset <> '')
);
CREATE INDEX ON payment (profile_id);
CREATE INDEX ON payment (from_type, from_norm);
CREATE INDEX ON payment (to_type, to_norm);
CREATE INDEX ON payment (txid_norm);

CREATE TABLE payment_item (
  payment_id uuid NOT NULL REFERENCES payment,
  item_id    uuid NOT NULL REFERENCES item,
  PRIMARY KEY (payment_id, item_id)
);
CREATE INDEX ON payment_item (item_id);

-- Taken off a page, never out of the record.
CREATE FUNCTION payment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'payments are removed from a profile, never deleted' USING ERRCODE = '42501';
  END IF;
  IF (NEW.id, NEW.created_by, NEW.created_at) IS DISTINCT FROM (OLD.id, OLD.created_by, OLD.created_at)
     OR OLD.removed_at IS NOT NULL AND NEW.removed_at IS DISTINCT FROM OLD.removed_at THEN
    RAISE EXCEPTION 'who recorded a payment, and that it was removed, stays as it is' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payment_guarded BEFORE UPDATE OR DELETE ON payment FOR EACH ROW EXECUTE FUNCTION payment_guard();

-- Rule 6 under a payment as under a claim.
CREATE FUNCTION payment_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM item WHERE id = NEW.item_id AND origin = 'CORREL8_EXPORT') THEN
    RAISE EXCEPTION 'material exported by Correl8 cannot support a payment' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payment_item_guarded BEFORE INSERT OR UPDATE ON payment_item FOR EACH ROW EXECUTE FUNCTION payment_item_guard();

-- MITRE ATT&CK technique ids, T1566 or T1566.001, on a claim about what somebody can do.
ALTER TABLE claim
  ADD COLUMN techniques text[] NOT NULL DEFAULT '{}',
  ADD CONSTRAINT techniques_look_like_techniques CHECK (
    array_to_string(techniques, ' ', '?') ~ '^(T[0-9]{4}(\.[0-9]{3})?( |$))*$'
    AND cardinality(techniques) = cardinality(string_to_array(array_to_string(techniques, ' ', '?'), ' '))),      -- one in each place
  ADD CONSTRAINT techniques_are_about_capability CHECK (techniques = '{}' OR section = 'CAPABILITY');

-- A payment in a finished version is held to the label it has now, as everything else in one is (0014).
CREATE OR REPLACE VIEW labelled (id, classification) AS
  SELECT id, classification FROM claim
  UNION ALL SELECT id, classification FROM item
  UNION ALL SELECT id, classification FROM event
  UNION ALL SELECT id, classification FROM relationship
  UNION ALL SELECT id, classification FROM profile
  UNION ALL SELECT a.id, i.classification FROM account a JOIN item i ON i.id = a.item_id
  UNION ALL SELECT id, classification FROM payment;

-- A report that gives a payment, or says whose an identifier is, hears when that changes (0013, 0021).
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
                 UNION ALL SELECT jsonb_path_query(content, '$.payments[*].id')) x
               WHERE jsonb_typeof(i) = 'string')
$$;
REINDEX INDEX version_holds_id;

-- Replacing the view gave it its first options back. It must go on reading `item` as the one who asks, or it would show what is in the trash (0022).
ALTER VIEW labelled SET (security_invoker = true);
