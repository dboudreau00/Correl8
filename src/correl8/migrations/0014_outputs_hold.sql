-- A version and a report are copies. What they were copied from can be labelled higher afterwards, so each one's parts are
-- kept beside it, and a reader is held to the stricter of the label printed and the label now.

CREATE VIEW labelled (id, classification) AS
  SELECT id, classification FROM claim
  UNION ALL SELECT id, classification FROM item
  UNION ALL SELECT id, classification FROM event
  UNION ALL SELECT id, classification FROM relationship
  UNION ALL SELECT id, classification FROM profile
  UNION ALL SELECT a.id, i.classification FROM account a JOIN item i ON i.id = a.item_id;

CREATE TABLE version_holds (
  version_id uuid NOT NULL REFERENCES profile_version,
  object_id  uuid NOT NULL,
  PRIMARY KEY (version_id, object_id)
);
CREATE TABLE report_holds (
  report_id uuid NOT NULL REFERENCES report,
  object_id uuid NOT NULL,
  PRIMARY KEY (report_id, object_id)
);
CREATE INDEX ON report_holds (object_id);
CREATE TRIGGER version_holds_permanent BEFORE UPDATE OR DELETE ON version_holds FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE TRIGGER report_holds_permanent BEFORE UPDATE OR DELETE ON report_holds FOR EACH ROW EXECUTE FUNCTION refuse_change();

INSERT INTO version_holds
  SELECT DISTINCT v.id, l.id FROM profile_version v, jsonb_path_query(v.content, '$.**.id') x
    JOIN labelled l ON l.id::text = x #>> '{}';
-- A report leaves out the sections it does not name, and what was labelled above it.
INSERT INTO report_holds
  SELECT DISTINCT r.id, l.id FROM report r JOIN profile_version v ON v.id = r.version_id, jsonb_path_query(v.content, '$.** ? (exists (@.id))') x
    JOIN labelled l ON l.id::text = x->>'id'
   WHERE (x->>'section' IS NULL OR x->>'section' = ANY(r.sections))
     AND (x->>'classification' IS NULL OR (x->>'classification')::tlp <= r.classification);

-- Our own analysis, known again by its words (exports.text_mark) as our files are by their bytes.
INSERT INTO exported_file (sha256, name)
  SELECT sha256(convert_to(btrim(regexp_replace(text_body, '[[:space:]]+', ' ', 'g')), 'UTF8')), 'analysis'
    FROM item WHERE origin = 'ANALYSIS_STYLE' AND btrim(text_body) <> ''
  ON CONFLICT DO NOTHING;

-- Rule 7, and one more: whoever graded the claim that names a person is not a second pair of eyes on that name.
CREATE OR REPLACE FUNCTION review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v profile_version;
BEGIN
  SELECT * INTO v FROM profile_version WHERE id = NEW.version_id;
  IF NEW.kind = 'INDEPENDENT' AND NEW.reviewer_id = v.author_id THEN
    RAISE EXCEPTION 'the author of a version cannot be its independent reviewer' USING ERRCODE = '23514';
  END IF;
  IF NEW.kind = 'SELF' AND NEW.reviewer_id <> v.author_id THEN
    RAISE EXCEPTION 'only the author can self-review' USING ERRCODE = '23514';
  END IF;
  IF NEW.kind = 'SELF' AND NEW.decision = 'APPROVED' AND v.names_person THEN
    RAISE EXCEPTION 'a version that names a real person needs an independent reviewer' USING ERRCODE = '23514';
  END IF;
  IF NEW.decision = 'APPROVED' AND v.names_person AND EXISTS (
       SELECT 1 FROM jsonb_array_elements(v.content->'claims') c
        WHERE c->>'section' = 'IDENTITY' AND c->'graded_by'->>'id' = NEW.reviewer_id::text) THEN
    RAISE EXCEPTION 'whoever graded the claim that names a person cannot approve the version that names them' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
