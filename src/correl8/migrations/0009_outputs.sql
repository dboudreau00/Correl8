-- Phase 2: what a version holds, readable without opening its content, and a record of everything Correl8 hands out.

-- The defaults fail closed: a version that does not say what it holds needs every clearance and a review.
ALTER TABLE profile_version
  ADD COLUMN classification tlp NOT NULL DEFAULT 'RED',
  ADD COLUMN sections text[] NOT NULL DEFAULT ARRAY['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'],
  ADD COLUMN needs_review boolean NOT NULL DEFAULT true,
  ADD CONSTRAINT a_named_person_needs_review CHECK (needs_review OR NOT names_person);

-- Behaviour and belief leave only with a stated reason.
ALTER TABLE report
  ADD COLUMN include_reason text NOT NULL DEFAULT '',
  ADD CONSTRAINT restricted_sections_need_a_reason
    CHECK (NOT sections && ARRAY['BEHAVIOUR', 'IDEOLOGY'] OR length(btrim(include_reason)) >= 5);
CREATE INDEX ON report (version_id);

-- A finished report can be marked superseded. Nothing else about it changes.
CREATE FUNCTION report_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'reports are superseded, never deleted' USING ERRCODE = '42501';
  END IF;
  IF to_jsonb(NEW) - 'superseded_at' - 'superseded_reason' IS DISTINCT FROM to_jsonb(OLD) - 'superseded_at' - 'superseded_reason'
     OR (OLD.superseded_at IS NOT NULL AND NEW.superseded_at IS DISTINCT FROM OLD.superseded_at) THEN
    RAISE EXCEPTION 'a finished report cannot be changed' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER report_guarded BEFORE UPDATE OR DELETE ON report FOR EACH ROW EXECUTE FUNCTION report_guard();

CREATE TRIGGER override_permanent BEFORE UPDATE OR DELETE ON gate_override FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- The hash of every file Correl8 made, so that one uploaded again is known for its own output (rule 6).
CREATE TABLE exported_file (
  sha256     bytea PRIMARY KEY CHECK (length(sha256) = 32),
  name       text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER exported_permanent BEFORE UPDATE OR DELETE ON exported_file FOR EACH ROW EXECUTE FUNCTION refuse_change();
