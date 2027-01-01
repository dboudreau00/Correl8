-- Things that happened, across profiles. A graded event needs a reason and accepted evidence, as a claim does.

CREATE TABLE event (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title          text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 300),
  kind           text NOT NULL CHECK (kind IN ('ATTACK', 'LEAK', 'SALE', 'DISPUTE', 'BAN', 'ARREST', 'TAKEDOWN', 'REBRAND',
                                               'SPLIT', 'RECRUITMENT', 'MEETING', 'OTHER')),
  starts_on      date NOT NULL,
  ends_on        date,
  precision      text NOT NULL DEFAULT 'DAY' CHECK (precision IN ('DAY', 'MONTH', 'YEAR')),
  summary        text NOT NULL DEFAULT '',
  location       text NOT NULL DEFAULT '',
  classification tlp NOT NULL DEFAULT 'AMBER',
  confidence     confidence,
  reliability    char(1) CHECK (reliability IN ('A', 'B', 'C', 'D', 'E', 'F')),
  credibility    char(1) CHECK (credibility IN ('1', '2', '3', '4', '5', '6')),
  rationale      text NOT NULL DEFAULT '',
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  removed_at     timestamptz,
  search         tsvector GENERATED ALWAYS AS (
                   to_tsvector('simple', title || ' ' || summary || ' ' || location)) STORED,
  CHECK (ends_on IS NULL OR ends_on >= starts_on),
  CHECK (num_nonnulls(confidence, reliability, credibility) IN (0, 3)),
  CHECK (confidence IS NULL OR length(btrim(rationale)) > 0)
);
CREATE INDEX ON event (starts_on DESC) WHERE removed_at IS NULL;
CREATE INDEX ON event USING gin (search);

CREATE TABLE event_participant (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  event_id   uuid NOT NULL REFERENCES event,
  profile_id uuid REFERENCES profile,      -- null: a name nobody has profiled
  name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
  part       text NOT NULL DEFAULT ''
);
CREATE INDEX ON event_participant (event_id);
CREATE INDEX ON event_participant (profile_id);

CREATE TABLE event_item (
  event_id uuid NOT NULL REFERENCES event,
  item_id  uuid NOT NULL REFERENCES item,
  PRIMARY KEY (event_id, item_id)
);
CREATE INDEX ON event_item (item_id);

CREATE FUNCTION event_support_holds(p_event uuid) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM event WHERE id = p_event AND confidence IS NOT NULL AND removed_at IS NULL)
     AND NOT EXISTS (SELECT 1 FROM event_item ei JOIN item i ON i.id = ei.item_id
                      WHERE ei.event_id = p_event AND i.state IN ('LINKED', 'SEALED') AND i.origin <> 'CORREL8_EXPORT') THEN
    RAISE EXCEPTION 'a graded event needs at least one accepted item' USING ERRCODE = '23514';
  END IF;
END $$;

CREATE FUNCTION check_event_support() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  e uuid;
BEGIN
  IF TG_TABLE_NAME = 'event' THEN
    PERFORM event_support_holds(NEW.id);
  ELSIF TG_TABLE_NAME = 'event_item' THEN
    PERFORM event_support_holds(CASE WHEN TG_OP = 'DELETE' THEN OLD.event_id ELSE NEW.event_id END);
  ELSE
    FOR e IN SELECT event_id FROM event_item WHERE item_id = NEW.id LOOP
      PERFORM event_support_holds(e);
    END LOOP;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER event_supported AFTER INSERT OR UPDATE ON event
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_event_support();
CREATE CONSTRAINT TRIGGER event_item_supported AFTER INSERT OR UPDATE OR DELETE ON event_item
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_event_support();
CREATE CONSTRAINT TRIGGER item_still_supports_event AFTER UPDATE OF state ON item
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_event_support();
