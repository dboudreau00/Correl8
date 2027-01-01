-- Full review of 0.5.0.

-- What a reason was given for: the fields its author was shown, with what each was and became. It covers that and nothing else. And the evidence
-- that shows it, without which it carries a low grade.
ALTER TABLE forum_link ADD COLUMN what jsonb NOT NULL DEFAULT '[]', ADD COLUMN item_id uuid REFERENCES item;
CREATE INDEX ON forum_link (item_id);
DROP INDEX forum_link_before_id_after_id_idx;
CREATE INDEX ON forum_link (before_id, after_id) WHERE removed_at IS NULL;

ALTER TABLE forum_link DISABLE TRIGGER forum_guarded;
-- Of a reason from before, what was shown is worked out from the sightings there were when it was given.
UPDATE forum_link k SET what = (
  SELECT coalesce(jsonb_agg(jsonb_build_object('name', f.name, 'was', f.was, 'now', f.now_) ORDER BY f.n), '[]')
    FROM forum_sighting b, forum_sighting a, LATERAL (VALUES
           (1, 'user ID', b.uid, a.uid, b.uid_norm, a.uid_norm), (2, 'name', b.handle, a.handle, b.handle_norm, a.handle_norm),
           (3, 'PGP key', b.key_fpr, a.key_fpr, b.key_fpr, a.key_fpr),
           (4, 'join date', coalesce(b.joined_on::text, ''), coalesce(a.joined_on::text, ''), coalesce(b.joined_on::text, ''), coalesce(a.joined_on::text, ''))
         ) f(n, name, was, now_, was_norm, now_norm)
   WHERE b.id = k.before_id AND a.id = k.after_id AND f.was <> '' AND f.now_ <> '' AND f.was_norm <> f.now_norm
     AND NOT EXISTS (SELECT 1 FROM forum_sighting m WHERE m.account_id = k.account_id AND m.id NOT IN (a.id, b.id) AND m.created_at <= k.created_at
                        AND (m.removed_at IS NULL OR m.removed_at > k.created_at) AND (m.seen_at, m.created_at, m.id) > (b.seen_at, b.created_at, b.id)
                        AND (m.seen_at, m.created_at, m.id) < (a.seen_at, a.created_at, a.id)
                        AND CASE f.n WHEN 1 THEN m.uid <> '' WHEN 2 THEN m.handle <> '' WHEN 3 THEN m.key_fpr <> '' ELSE m.joined_on IS NOT NULL END));
ALTER TABLE forum_link ENABLE TRIGGER forum_guarded;

CREATE OR REPLACE FUNCTION forum_link_own() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT count(*) FROM forum_sighting WHERE id IN (NEW.before_id, NEW.after_id) AND account_id = NEW.account_id) <> 2 THEN
    RAISE EXCEPTION 'a link joins two sightings of one account' USING ERRCODE = '23514';
  ELSIF jsonb_typeof(NEW.what) <> 'array' OR NEW.what = '[]' THEN
    RAISE EXCEPTION 'a link says which change it is a reason for' USING ERRCODE = '23514';
  ELSIF NEW.confidence <> 'LOW' AND NEW.item_id IS NULL OR NEW.item_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM item i JOIN forum_account x ON x.profile_id = i.profile_id WHERE i.id = NEW.item_id AND x.id = NEW.account_id
             AND i.origin <> 'CORREL8_EXPORT' AND (NEW.confidence = 'LOW' OR i.state IN ('LINKED', 'SEALED'))) THEN
    RAISE EXCEPTION 'above low, a link rests on accepted evidence of its own profile' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;

-- A forum as compared, as `identifiers.forum_key` has it. An address was its host without the port where it was written with its scheme, and with it where not.
CREATE FUNCTION forum_key(name text) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
  t text := lower(btrim(regexp_replace(normalize(name, NFKC), '\s+', ' ', 'g')));
  m text[] := regexp_match(t, '^(?:([a-z][a-z0-9+.-]*)://)?(?:[^/@\s]*@)?(?:www\.)?((?:[\w-]+\.)*[\w-]+)\.?(?::(\d{1,5}))?(?:[/?#]\S*)?$');
BEGIN
  IF m IS NULL OR m[1] IS NULL AND strpos(m[2], '.') = 0 THEN
    RETURN t;
  END IF;
  RETURN m[2] || CASE WHEN m[3] IS NULL OR m[3] IN ('80', '443') THEN '' ELSE ':' || m[3] END;
END $$;
ALTER TABLE forum_account DISABLE TRIGGER forum_guarded;
ALTER TABLE forum_remark DISABLE TRIGGER forum_guarded;
UPDATE forum_account SET forum_norm = forum_key(forum) WHERE forum_norm <> forum_key(forum) AND forum_key(forum) <> '';
UPDATE forum_remark SET forum_norm = forum_key(forum) WHERE forum_norm <> forum_key(forum) AND forum_key(forum) <> '';
ALTER TABLE forum_account ENABLE TRIGGER forum_guarded;
ALTER TABLE forum_remark ENABLE TRIGGER forum_guarded;
-- One by one: two that turn out to be the same ID on one profile both stay, and the second keeps the form it had.
DO $$
DECLARE r record; was text; fresh text;
BEGIN
  FOR r IN SELECT id, profile_id, platform, norm FROM account WHERE type = 'FORUM_UID' AND btrim(platform) <> '' ORDER BY created_at, id LOOP
    was := lower(regexp_replace(btrim(r.platform), '\s+', ' ', 'g')) || ' ';
    fresh := forum_key(r.platform) || ' ' || substr(r.norm, length(was) + 1);
    IF starts_with(r.norm, was) AND fresh <> r.norm AND NOT EXISTS (
         SELECT 1 FROM account o WHERE o.profile_id = r.profile_id AND o.type = 'FORUM_UID' AND o.norm = fresh) THEN
      UPDATE account SET norm = fresh WHERE id = r.id;
    END IF;
  END LOOP;
END $$;

-- An administrator's word that a firm is the one of a connection that ended, and came back with another key.
ALTER TABLE partner ADD COLUMN follows uuid REFERENCES partner;
-- The keys a firm signed with, and those it says were its own, so that nobody reads every statement again to know.
CREATE TABLE partner_key (
  partner_id  uuid NOT NULL REFERENCES partner,
  fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  used        boolean NOT NULL,                                  -- seen on a statement. Otherwise only said, which is worth less
  at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (partner_id, fingerprint)
);
INSERT INTO partner_key (partner_id, fingerprint, used)
  SELECT DISTINCT t.partner_id, encode(sha256(s.signed_by), 'hex'), true FROM share_state s JOIN share_thread t ON t.id = s.thread_id WHERE NOT s.ours;
INSERT INTO partner_key (partner_id, fingerprint, used)
  SELECT DISTINCT t.partner_id, w #>> '{}', false FROM share_state s JOIN share_thread t ON t.id = s.thread_id,
         LATERAL jsonb_path_query(convert_from(s.body, 'UTF8')::jsonb, '$.was[*]') w
   WHERE NOT s.ours AND jsonb_typeof(w) = 'string' AND w #>> '{}' ~ '^[0-9a-f]{64}$'
  ON CONFLICT DO NOTHING;
-- A key that was only said to be a firm's own no longer makes whoever turns up with it one source with that firm.
ALTER TABLE share_source DISABLE TRIGGER USER;
DELETE FROM share_source s WHERE NOT EXISTS (SELECT 1 FROM partner_key k WHERE k.used AND k.fingerprint = s.fingerprint)
   AND NOT EXISTS (SELECT 1 FROM partner p WHERE encode(sha256(p.public_key), 'hex') = s.fingerprint);
ALTER TABLE share_source ENABLE TRIGGER USER;
-- Which kinds of entry were read when what waits was counted. An update that reads more counts once again.
ALTER TABLE share_thread ADD COLUMN counted_for text NOT NULL DEFAULT '';

-- Whether a claim rests on nothing but what a partner told us and nobody here has judged. One without any support is somebody's own word.
CREATE FUNCTION only_told(claim uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT count(*) > 0 AND bool_and(i.state = 'POSSIBLE' AND EXISTS (SELECT 1 FROM share_receipt r WHERE r.item_id = i.id))
    FROM claim_item ci JOIN item i ON i.id = ci.item_id WHERE ci.claim_id = claim AND ci.role = 'SUPPORTS'
$$;
-- As 0028 has it, except that a partner's own word, until it is judged, does not put an actor into a group that was chosen for that partner.
CREATE OR REPLACE FUNCTION partner_may_get(firm uuid, page uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM partner WHERE id = firm AND everything)
      OR EXISTS (SELECT 1 FROM partner_scope WHERE partner_id = firm AND profile_id = page)
      OR EXISTS (SELECT 1 FROM partner_scope s JOIN relationship r ON r.target_id = s.profile_id AND r.source_id = page
                               JOIN profile p ON p.id = r.source_id LEFT JOIN claim c ON c.id = r.claim_id
                  WHERE s.partner_id = firm AND s.members AND p.kind = 'INDIVIDUAL' AND r.type IN ('MEMBER_OF', 'LEADS', 'AFFILIATE_OF')
                    AND NOT r.suggested AND r.removed_at IS NULL AND c.withdrawn_at IS NULL AND NOT only_told(c.id)
                    AND (r.valid_to IS NULL OR r.valid_to >= current_date))
$$;

-- Every rule names the schemas it reads. Without that, Postgres looks at the session's temporary tables first, and a temporary table called
-- `installation`, or even `pg_roles`, would answer in place of the real one. A test lists any function that forgets it.
DO $$
DECLARE f regprocedure;
BEGIN
  FOR f IN SELECT p.oid FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f' AND p.proconfig IS NULL
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = public, pg_temp', f);
  END LOOP;
END $$;
