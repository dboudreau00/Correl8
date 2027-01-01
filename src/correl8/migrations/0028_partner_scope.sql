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
