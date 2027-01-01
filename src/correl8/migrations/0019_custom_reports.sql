-- Reports put together by hand, each from a frozen version like every other.

-- What a version can offer such a report beyond what it says itself: every accepted item and the notes, each under its own
-- label. The version's content holds the hash of this. It stays out of the content, and out of version_holds, because all
-- that is there counts towards the version's label and is printed by the standard reports.
CREATE TABLE version_offer (
  version_id uuid PRIMARY KEY REFERENCES profile_version,
  content    jsonb NOT NULL
);
CREATE TRIGGER version_offer_permanent BEFORE UPDATE OR DELETE ON version_offer FOR EACH ROW EXECUTE FUNCTION refuse_change();

ALTER TABLE report
  DROP CONSTRAINT report_type_check,
  ADD CONSTRAINT report_type_check CHECK (type IN ('WORKING', 'ONE_PAGE', 'ACTOR', 'ATTRIBUTION', 'STIX', 'EVIDENCE_PACK', 'CUSTOM')),
  -- Elsewhere a name goes in because the version was submitted to name somebody. Here somebody chose it again.
  ADD CONSTRAINT a_chosen_name_needs_a_reason
    CHECK (type <> 'CUSTOM' OR NOT 'IDENTITY' = ANY(sections) OR length(btrim(include_reason)) >= 5);

-- Rule 7 again: a name leaves only after a second pair of eyes.
CREATE FUNCTION custom_report_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF 'IDENTITY' = ANY(NEW.sections) AND NOT EXISTS (
       SELECT 1 FROM profile_version v JOIN review r ON r.version_id = v.id
        WHERE v.id = NEW.version_id AND v.names_person AND r.kind = 'INDEPENDENT' AND r.decision = 'APPROVED') THEN
    RAISE EXCEPTION 'a real person is named only from a version somebody else approved' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER custom_report_guarded BEFORE INSERT ON report FOR EACH ROW WHEN (NEW.type = 'CUSTOM') EXECUTE FUNCTION custom_report_guard();

-- Choices kept for the next report. There is no place for a reason in one: that is given each time.
CREATE TABLE report_template (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id       uuid NOT NULL REFERENCES app_user,
  name           text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
  parts          text[] NOT NULL,
  recipient      text NOT NULL DEFAULT '',
  introduction   text NOT NULL DEFAULT '',
  appendix_kinds text[] NOT NULL DEFAULT '{}',
  shared         boolean NOT NULL DEFAULT false,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON report_template (owner_id);
