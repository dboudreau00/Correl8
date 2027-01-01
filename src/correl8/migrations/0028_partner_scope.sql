-- A connection carries only the profiles and groups that were chosen for it. docs/design/partners.md says why it is so. One that was made
-- before carries nothing until an administrator has chosen.

ALTER TABLE partner ADD COLUMN everything boolean NOT NULL DEFAULT false;      -- every profile may be sent to them, later ones too. Otherwise those below

-- The actors and groups that may be sent to a partner, chosen when its key is made and changed later. None chosen: none may be.
CREATE TABLE partner_scope (
  partner_id uuid NOT NULL REFERENCES partner,
  profile_id uuid NOT NULL REFERENCES profile,
  members    boolean NOT NULL DEFAULT false,                -- for a group: its members' profiles too, also of those who join it later
  added_by   uuid NOT NULL REFERENCES app_user,
  added_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (partner_id, profile_id)
);
CREATE INDEX ON partner_scope (profile_id);
CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON partner_scope
  FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing();

-- Whether a profile may be sent to a partner at all. A member is an actor with an accepted tie to the group that has not ended.
CREATE FUNCTION partner_may_get(firm uuid, page uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM partner WHERE id = firm AND everything)
      OR EXISTS (SELECT 1 FROM partner_scope WHERE partner_id = firm AND profile_id = page)
      OR EXISTS (SELECT 1 FROM partner_scope s JOIN relationship r ON r.target_id = s.profile_id AND r.source_id = page
                               JOIN profile p ON p.id = r.source_id LEFT JOIN claim c ON c.id = r.claim_id
                  WHERE s.partner_id = firm AND s.members AND p.kind = 'INDIVIDUAL' AND r.type IN ('MEMBER_OF', 'LEADS', 'AFFILIATE_OF')
                    AND NOT r.suggested AND r.removed_at IS NULL AND c.withdrawn_at IS NULL AND (r.valid_to IS NULL OR r.valid_to >= current_date))
$$;

-- Of ours: whether anything of our profile is in it. The trigger reads that from the signed bytes. NULL, from before, counts as yes.
ALTER TABLE share_state ADD COLUMN holds boolean;

CREATE OR REPLACE FUNCTION share_state_allowed() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p    partner;
  page uuid;
  said jsonb;
BEGIN
  SELECT x.* INTO p FROM partner x JOIN share_thread t ON t.partner_id = x.id WHERE t.id = NEW.thread_id;
  SELECT profile_id INTO page FROM share_thread WHERE id = NEW.thread_id;
  NEW.holds := false;
  IF NEW.ours THEN
    said := convert_from(NEW.body, 'UTF8')::jsonb;
    NEW.holds := coalesce(jsonb_array_length(said -> 'entries'), 0) > 0 OR coalesce(said ->> 'title', '') <> '';
  END IF;
  IF NOT sharing_allowed() THEN
    RAISE EXCEPTION 'sharing with other firms is off' USING ERRCODE = '42501';
  ELSIF p.state <> 'ACTIVE' THEN
    RAISE EXCEPTION 'the connection with this firm is not up' USING ERRCODE = '42501';
  ELSIF NEW.ours AND (p.most IS NULL OR NEW.label > p.most) THEN
    RAISE EXCEPTION 'nothing with that label may leave for this firm' USING ERRCODE = '42501';
  ELSIF NEW.holds AND NOT coalesce(partner_may_get(p.id, page), false) THEN
    RAISE EXCEPTION 'this profile was not chosen for this firm' USING ERRCODE = '42501';
  ELSIF NEW.label > 'AMBER' THEN
    RAISE EXCEPTION 'TLP:AMBER+STRICT and TLP:RED are not shared between firms' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;

-- As before, and a partner cannot have every profile chosen for itself either.
CREATE FUNCTION partner_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(current_setting('correl8.partner', true), '') <> '' AND NEW.everything IS DISTINCT FROM OLD.everything THEN
    RAISE EXCEPTION 'a partner cannot change its own connection' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER partner_scope_guarded BEFORE UPDATE ON partner FOR EACH ROW EXECUTE FUNCTION partner_scope_guard();

-- Everything that was ever taken from a partner, and what it became here. Only added to: denying a newer wording later, rewording what was
-- taken or moving it to another profile does not make it ours to pass on.
CREATE TABLE share_told (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  thread_id uuid NOT NULL REFERENCES share_thread,
  key       text NOT NULL,
  digest    text NOT NULL,                                 -- of the words that were taken
  origin    text[] NOT NULL,
  label     tlp NOT NULL,
  object_id uuid,                                          -- the alias, account, claim, event or tie it became
  at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON share_told (thread_id);
CREATE INDEX ON share_told (object_id);
CREATE TRIGGER share_told_permanent BEFORE UPDATE OR DELETE ON share_told FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON share_told FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing();
INSERT INTO share_told (thread_id, key, digest, origin, label, at)
SELECT thread_id, key, digest, origin, label, decided_at FROM share_decision WHERE decision = 'TAKEN';

-- When the number of things to decide was last worked out. It is done again when the profile has changed since.
ALTER TABLE share_thread ADD COLUMN counted_at timestamptz NOT NULL DEFAULT now();
-- Somebody here decided or changed something on it that the other firm has not been sent.
ALTER TABLE share_thread ADD COLUMN unsent boolean NOT NULL DEFAULT false;

-- A number can be moved on by a partner's word, so it is wide enough that nobody uses it up.
ALTER TABLE share_thread ALTER COLUMN our_number TYPE bigint, ALTER COLUMN delivered TYPE bigint, ALTER COLUMN their_number TYPE bigint;
ALTER TABLE share_state ALTER COLUMN number TYPE bigint;
ALTER TABLE share_receipt ALTER COLUMN number TYPE bigint;

-- Every table that hangs on a profile, by whatever way, and not a list somebody has to remember to add to. The sharing tables themselves
-- and alerts are what serving a partner writes.
DO $$
DECLARE
  t regclass;
BEGIN
  FOR t IN WITH RECURSIVE hangs AS (SELECT 'profile'::regclass::oid AS t
             UNION SELECT c.conrelid FROM pg_constraint c JOIN hangs h ON c.confrelid = h.t WHERE c.contype = 'f')
           SELECT hangs.t::regclass FROM hangs WHERE NOT EXISTS (SELECT 1 FROM pg_trigger g WHERE g.tgrelid = hangs.t AND g.tgname = 'partner_writes_nothing')
             AND hangs.t::regclass::text NOT IN ('alert', 'share_thread', 'share_state', 'share_file', 'first_steps_hidden') LOOP
    EXECUTE format('CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON %s FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing()', t);
  END LOOP;
END $$;

-- And no statement in our name: what we say is released by a person here.
CREATE FUNCTION share_state_ours_is_ours() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.ours AND coalesce(current_setting('correl8.partner', true), '') <> '' THEN
    RAISE EXCEPTION 'nothing is said in our name while a partner is served' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER share_state_ours_is_ours BEFORE INSERT ON share_state FOR EACH ROW EXECUTE FUNCTION share_state_ours_is_ours();

-- Which source group the words of a firm count in here, by the key they are signed with. Written once: an analyst who sets one text
-- apart does not change where the next one goes.
CREATE TABLE share_source (
  fingerprint  text PRIMARY KEY CHECK (length(fingerprint) = 64),
  origin_group uuid NOT NULL,
  at           timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER partner_writes_nothing BEFORE INSERT OR UPDATE OR DELETE ON share_source FOR EACH STATEMENT EXECUTE FUNCTION partner_writes_nothing();
INSERT INTO share_source (fingerprint, origin_group)
SELECT DISTINCT ON (o) o, i.origin_group FROM share_receipt r CROSS JOIN LATERAL unnest(r.origin) AS o JOIN item i ON i.id = r.item_id ORDER BY o, i.created_at, i.id;
