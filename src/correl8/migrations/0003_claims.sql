-- Phase 2: claims, versions, reviews, reports.

CREATE TABLE claim (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id      uuid NOT NULL REFERENCES profile,
  section         text NOT NULL CHECK (section IN ('OVERVIEW', 'ACTIVITY', 'CAPABILITY', 'GROUPS', 'STYLE',
                                                   'BEHAVIOUR', 'IDEOLOGY', 'ATTRIBUTION', 'IDENTITY')),
  label           text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
  value           text NOT NULL CHECK (length(btrim(value)) > 0),
  key_judgement   boolean NOT NULL DEFAULT false,
  stance          text CHECK (stance IN ('STATED', 'OBSERVED', 'INFERRED')),
  -- All six are null together until the claim is graded.
  confidence      confidence,
  reliability     char(1) CHECK (reliability IN ('A', 'B', 'C', 'D', 'E', 'F')),
  credibility     char(1) CHECK (credibility IN ('1', '2', '3', '4', '5', '6')),
  basis           text CHECK (basis IN ('DIRECT_OBSERVATION', 'THIRD_PARTY_REPORT', 'ANALYST_INFERENCE',
                                        'SELF_CLAIM', 'LEGAL_PROCESS')),
  graded_by       uuid REFERENCES app_user,
  graded_at       timestamptz,
  rationale       text NOT NULL DEFAULT '',
  lowered_from    confidence,          -- set when the engine dropped the grade
  lowered_reason  text,
  contradiction_note text,             -- how the contradicting material was dealt with
  second_review_by uuid REFERENCES app_user,
  second_review_at timestamptz,
  observed_at     timestamptz,
  valid_from      date,
  valid_to        date,
  last_reviewed_at timestamptz NOT NULL DEFAULT now(),
  withdrawn_at    timestamptz,
  withdrawn_reason text,
  classification  tlp NOT NULL DEFAULT 'AMBER',
  created_by      uuid NOT NULL REFERENCES app_user,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CHECK (num_nonnulls(confidence, reliability, credibility, basis, graded_by, graded_at) IN (0, 6)),
  CHECK (confidence IS NULL OR length(btrim(rationale)) > 0),            -- rule 2, first half
  CHECK (second_review_by IS NULL OR second_review_by <> graded_by),
  CHECK (withdrawn_at IS NULL OR length(btrim(coalesce(withdrawn_reason, ''))) > 0)
);
CREATE INDEX ON claim (profile_id, section);

CREATE TABLE claim_item (
  claim_id   uuid NOT NULL REFERENCES claim,
  item_id    uuid NOT NULL REFERENCES item,
  role       text NOT NULL CHECK (role IN ('SUPPORTS', 'CONTRADICTS')),
  note       text NOT NULL DEFAULT '',
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (claim_id, item_id)
);
CREATE INDEX ON claim_item (item_id);

-- Rules 1, 2 and 6, asked when the transaction commits, whichever table changed:
-- a graded claim rests on at least one item, and every item it rests on has been
-- accepted as concerning this actor and did not come from Correl8 itself.
CREATE FUNCTION claim_support_holds(p_claim uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  good integer;
  bad  text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM claim WHERE id = p_claim AND confidence IS NOT NULL AND withdrawn_at IS NULL) THEN
    RETURN;
  END IF;
  SELECT count(*) FILTER (WHERE i.state IN ('LINKED', 'SEALED') AND i.origin <> 'CORREL8_EXPORT'),
         min(CASE WHEN i.origin = 'CORREL8_EXPORT' THEN 'material exported by Correl8 cannot support a claim'
                  WHEN i.state = 'POSSIBLE' THEN 'a possible cannot support a graded claim'
                  WHEN i.state = 'RULED_OUT' THEN 'ruled-out material cannot support a graded claim' END)
    INTO good, bad
    FROM claim_item ci JOIN item i ON i.id = ci.item_id
   WHERE ci.claim_id = p_claim AND ci.role = 'SUPPORTS';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION '%', bad USING ERRCODE = '23514';
  END IF;
  IF good = 0 THEN
    RAISE EXCEPTION 'a graded claim needs at least one supporting item' USING ERRCODE = '23514';
  END IF;
END $$;

CREATE FUNCTION check_claim_support() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  c uuid;
BEGIN
  IF TG_TABLE_NAME = 'claim' THEN
    PERFORM claim_support_holds(NEW.id);
  ELSIF TG_TABLE_NAME = 'claim_item' THEN
    PERFORM claim_support_holds(CASE WHEN TG_OP = 'DELETE' THEN OLD.claim_id ELSE NEW.claim_id END);
  ELSE
    FOR c IN SELECT claim_id FROM claim_item WHERE item_id = NEW.id LOOP
      PERFORM claim_support_holds(c);
    END LOOP;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER claim_supported AFTER INSERT OR UPDATE ON claim
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_claim_support();
CREATE CONSTRAINT TRIGGER claim_item_supported AFTER INSERT OR UPDATE OR DELETE ON claim_item
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_claim_support();
CREATE CONSTRAINT TRIGGER item_still_supports AFTER UPDATE OF state ON item
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_claim_support();

-- "Not assessed, because..." is a valid answer to a mandatory section.
CREATE TABLE section_assessment (
  profile_id  uuid NOT NULL REFERENCES profile,
  section     text NOT NULL CHECK (section IN ('GROUPS', 'STYLE', 'BEHAVIOUR', 'IDEOLOGY')),
  assessed    boolean NOT NULL,
  reason      text NOT NULL DEFAULT '',
  recorded_by uuid NOT NULL REFERENCES app_user,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, section),
  CHECK (assessed OR length(btrim(reason)) >= 5)
);

-- ---------------------------------------------------------------- versions and reports

CREATE TABLE profile_version (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id     uuid NOT NULL REFERENCES profile,
  number         integer NOT NULL,
  purpose        text NOT NULL CHECK (purpose IN ('WORKING', 'ACTOR', 'ATTRIBUTION')),
  content        jsonb NOT NULL,
  content_sha256 bytea NOT NULL,
  policy_id      integer NOT NULL REFERENCES policy_version,
  names_person   boolean NOT NULL,
  author_id      uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (profile_id, number)
);
CREATE TRIGGER version_permanent BEFORE UPDATE OR DELETE ON profile_version FOR EACH ROW EXECUTE FUNCTION refuse_change();

CREATE TABLE gate_override (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version_id uuid NOT NULL REFERENCES profile_version,
  gate       text NOT NULL,
  reason     text NOT NULL CHECK (length(btrim(reason)) >= 10),
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (version_id, gate)
);

CREATE TABLE review (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version_id  uuid NOT NULL REFERENCES profile_version,
  kind        text NOT NULL CHECK (kind IN ('INDEPENDENT', 'SELF')),
  reviewer_id uuid NOT NULL REFERENCES app_user,
  decision    text NOT NULL CHECK (decision IN ('APPROVED', 'RETURNED')),
  note        text NOT NULL DEFAULT '',
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- Rule 7. A self-review is its own kind, and never passes a version naming a person.
CREATE FUNCTION review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
  RETURN NEW;
END $$;
CREATE TRIGGER review_guarded BEFORE INSERT ON review FOR EACH ROW EXECUTE FUNCTION review_guard();
CREATE TRIGGER review_permanent BEFORE UPDATE OR DELETE ON review FOR EACH ROW EXECUTE FUNCTION refuse_change();

CREATE TABLE report (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version_id     uuid NOT NULL REFERENCES profile_version,
  profile_id     uuid NOT NULL REFERENCES profile,
  type           text NOT NULL CHECK (type IN ('WORKING', 'ONE_PAGE', 'ACTOR', 'ATTRIBUTION', 'STIX', 'EVIDENCE_PACK')),
  sections       text[] NOT NULL DEFAULT '{}',
  classification tlp NOT NULL,
  blob_id        uuid NOT NULL REFERENCES blob,
  superseded_at  timestamptz,
  superseded_reason text,
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON report (profile_id, created_at DESC);
