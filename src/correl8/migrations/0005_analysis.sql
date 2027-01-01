-- Phase 4: typing signature, behaviour, motivation, attribution.

CREATE TABLE style_calibration (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  method         text NOT NULL,
  language       text NOT NULL,
  accounts       integer NOT NULL,
  same_pairs     integer NOT NULL,
  different_pairs integer NOT NULL,
  -- Score needed for each band, and how often two different people reached it.
  thresholds     jsonb NOT NULL,
  false_match    jsonb NOT NULL,
  missed_match   jsonb NOT NULL,
  synthetic      boolean NOT NULL,     -- made-up writers prove the code, not the method
  created_by     uuid REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE style_fingerprint (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id    uuid NOT NULL REFERENCES profile,
  method        text NOT NULL,
  language      text NOT NULL,
  words         integer NOT NULL,
  messages      integer NOT NULL,
  sufficiency   text NOT NULL CHECK (sufficiency IN ('INSUFFICIENT', 'PROVISIONAL', 'SUFFICIENT')),
  inputs        jsonb NOT NULL,
  inputs_sha256 bytea NOT NULL,
  features      jsonb NOT NULL,
  habits        jsonb NOT NULL,         -- the readable part
  rhythm        jsonb NOT NULL,
  created_by    uuid NOT NULL REFERENCES app_user,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON style_fingerprint (profile_id, created_at DESC);

CREATE TABLE style_comparison (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id     uuid NOT NULL REFERENCES profile,
  other_id       uuid NOT NULL REFERENCES profile,
  language       text NOT NULL,
  words          integer NOT NULL,
  other_words    integer NOT NULL,
  background     integer NOT NULL,       -- unrelated writers compared against
  score          numeric(4, 3),
  band           text NOT NULL CHECK (band IN ('INSUFFICIENT_TEXT', 'NO_BACKGROUND', 'INCONSISTENT', 'INCONCLUSIVE',
                                               'CONSISTENT', 'STRONGLY_CONSISTENT')),
  reasons        jsonb NOT NULL,
  calibration_id uuid REFERENCES style_calibration,
  created_by     uuid NOT NULL REFERENCES app_user,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (profile_id <> other_id),
  CHECK ((band IN ('INSUFFICIENT_TEXT', 'NO_BACKGROUND')) = (score IS NULL))
);
CREATE INDEX ON style_comparison (profile_id, created_at DESC);

CREATE TABLE indicator (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id       uuid NOT NULL REFERENCES profile,
  dimension        text NOT NULL CHECK (dimension IN ('MOTIVATION', 'RISK', 'CONFLICT', 'TRUST', 'STATUS', 'INFLUENCE', 'TEMPO')),
  statement        text NOT NULL CHECK (length(btrim(statement)) >= 5),
  mode             text NOT NULL CHECK (mode IN ('OBSERVED', 'INFERRED')),
  counter_evidence text NOT NULL CHECK (length(btrim(counter_evidence)) >= 3),
  claim_id         uuid NOT NULL REFERENCES claim,
  created_by       uuid NOT NULL REFERENCES app_user,
  created_at       timestamptz NOT NULL DEFAULT now(),
  removed_at       timestamptz
);
CREATE INDEX ON indicator (profile_id);

CREATE TABLE indicator_excerpt (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  indicator_id uuid NOT NULL REFERENCES indicator ON DELETE CASCADE,
  item_id      uuid NOT NULL REFERENCES item,
  quote        text NOT NULL CHECK (length(btrim(quote)) > 0),
  said_at      timestamptz NOT NULL
);
CREATE INDEX ON indicator_excerpt (indicator_id);

CREATE FUNCTION indicator_has_excerpts() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  target uuid := CASE WHEN TG_TABLE_NAME = 'indicator' THEN NEW.id ELSE OLD.indicator_id END;
BEGIN
  IF EXISTS (SELECT 1 FROM indicator WHERE id = target AND removed_at IS NULL)
     AND (SELECT count(*) FROM indicator_excerpt WHERE indicator_id = target) < 3 THEN
    RAISE EXCEPTION 'an indicator needs at least three dated excerpts' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER indicator_supported AFTER INSERT OR UPDATE ON indicator
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION indicator_has_excerpts();
CREATE CONSTRAINT TRIGGER excerpt_removed AFTER DELETE ON indicator_excerpt
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION indicator_has_excerpts();

CREATE TABLE motivation (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,
  value      text NOT NULL CHECK (value IN ('accidental', 'coercion', 'dominance', 'ideology', 'notoriety',
                                            'organizational-gain', 'personal-gain', 'personal-satisfaction',
                                            'revenge', 'unpredictable')),
  rank       text NOT NULL CHECK (rank IN ('PRIMARY', 'SECONDARY', 'PERSONAL')),
  claim_id   uuid NOT NULL REFERENCES claim,
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  removed_at timestamptz
);
CREATE UNIQUE INDEX one_primary_motivation ON motivation (profile_id) WHERE rank = 'PRIMARY' AND removed_at IS NULL;
CREATE UNIQUE INDEX motivation_once ON motivation (profile_id, value) WHERE removed_at IS NULL;

CREATE TABLE hypothesis (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id uuid NOT NULL REFERENCES profile,
  statement  text NOT NULL CHECK (length(btrim(statement)) >= 5),
  names_person boolean NOT NULL DEFAULT false,
  status     text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'LEADING', 'REJECTED')),
  reason     text NOT NULL DEFAULT '',
  created_by uuid NOT NULL REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  removed_at timestamptz,
  CHECK (status <> 'REJECTED' OR length(btrim(reason)) >= 5)
);
CREATE INDEX ON hypothesis (profile_id);
CREATE UNIQUE INDEX one_leading_hypothesis ON hypothesis (profile_id) WHERE status = 'LEADING' AND removed_at IS NULL;

CREATE TABLE hypothesis_item (
  hypothesis_id uuid NOT NULL REFERENCES hypothesis,
  item_id       uuid NOT NULL REFERENCES item,
  stance        text NOT NULL CHECK (stance IN ('CONSISTENT', 'INCONSISTENT', 'NOT_APPLICABLE')),
  updated_by    uuid NOT NULL REFERENCES app_user,
  PRIMARY KEY (hypothesis_id, item_id)
);
