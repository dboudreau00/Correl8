-- Evidence that is kept, provably: a check value for each key, a trash in place of deletion at once, warnings before the clock
-- deletes, the case file's own references, and a time of day for what happened (docs/design/evidence.md).

-- What a key is known by: the first 8 hex characters of HMAC-SHA256(key, 'correl8/key-check/v1'). Never the key. The server compares
-- it before it takes a file in, so that a wrong CORREL8_KEK stops the start and not the day a file is wanted.
CREATE TABLE key_check (
  kek_id      text PRIMARY KEY CHECK (length(kek_id) BETWEEN 1 AND 100),
  check_value text NOT NULL CHECK (check_value ~ '^[0-9a-f]{8}$'),
  noted_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER key_check_permanent BEFORE UPDATE OR DELETE ON key_check FOR EACH ROW EXECUTE FUNCTION refuse_change();

-- The case file's own names for things. They follow the label and the visibility of the profile they are on.
ALTER TABLE profile
  ADD COLUMN case_reference  text NOT NULL DEFAULT '' CHECK (length(case_reference) <= 200),
  ADD COLUMN legal_basis     text NOT NULL DEFAULT '' CHECK (length(legal_basis) <= 2000),
  ADD COLUMN officer_in_case text NOT NULL DEFAULT '' CHECK (length(officer_in_case) <= 200);

-- occurred_offset: minutes east of UTC at the place the time was read, and null when only the day is known.
-- retention_warned_at: when the owner and the administrators were last told that the original is about to go. No warning, no deletion.
-- trashed_at: deleted by a person, and out of sight until it is restored or purged at purge_after.
ALTER TABLE item
  ADD COLUMN exhibit_ref         text NOT NULL DEFAULT '' CHECK (length(exhibit_ref) <= 100),
  ADD COLUMN occurred_offset     integer CHECK (occurred_offset BETWEEN -840 AND 840),
  ADD COLUMN retention_warned_at timestamptz,
  ADD COLUMN trashed_at          timestamptz,
  ADD COLUMN trashed_by          uuid REFERENCES app_user,
  ADD COLUMN trash_reason        text,
  ADD COLUMN purge_after         timestamptz,
  ADD COLUMN trash_warned_at     timestamptz,
  ADD CONSTRAINT trash_is_whole CHECK (trashed_at IS NULL OR (trashed_by IS NOT NULL AND purge_after IS NOT NULL
                                                              AND length(btrim(coalesce(trash_reason, ''))) > 0)),
  ADD CONSTRAINT evidence_is_not_trashed CHECK (trashed_at IS NULL OR state IN ('POSSIBLE', 'RULED_OUT'));
CREATE INDEX item_trash ON item (purge_after) WHERE trashed_at IS NOT NULL AND purged_at IS NULL;
CREATE INDEX item_exhibit_ref ON item (lower(exhibit_ref)) WHERE exhibit_ref <> '';

-- A time of day is local to where it was read, so it comes with its distance from UTC, in minutes.
ALTER TABLE event
  ADD COLUMN starts_time time,
  ADD COLUMN ends_time   time,
  ADD COLUMN utc_offset  integer CHECK (utc_offset BETWEEN -840 AND 840),
  ADD CONSTRAINT a_time_has_its_offset CHECK ((starts_time IS NULL AND ends_time IS NULL) OR utc_offset IS NOT NULL),
  ADD CONSTRAINT a_time_is_of_a_day CHECK ((starts_time IS NULL AND ends_time IS NULL) OR precision = 'DAY'),
  ADD CONSTRAINT an_end_time_has_a_start CHECK (ends_time IS NULL OR starts_time IS NOT NULL);

-- What is in the trash is absent for the application, whatever the query: lists, search, counts, exports and look-alike matching
-- cannot forget to leave it out. Only a transaction that says so (items.py, the trash functions) sees it. A purged item is a
-- title, a hash and a history, as before, and is seen again. The owner of the tables sees every row: migrations, key rotation, dumps.
ALTER TABLE item ENABLE ROW LEVEL SECURITY;
CREATE POLICY out_of_the_trash ON item
  USING (trashed_at IS NULL OR purged_at IS NOT NULL OR coalesce(current_setting('correl8.trash', true), '') = 'on');
-- The view is read as whoever asks, or it would show the application what the policy hides.
ALTER VIEW labelled SET (security_invoker = true);

-- A finished report is permanent, so what it cites is kept. The application decides more widely what is held (items.held);
-- this is the part nobody can code around. A working export is a draft and holds nothing.
CREATE FUNCTION item_kept() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF ((NEW.trashed_at IS NOT NULL AND OLD.trashed_at IS NULL) OR (NEW.purged_at IS NOT NULL AND OLD.purged_at IS NULL))
     AND EXISTS (SELECT 1 FROM report_holds h JOIN report r ON r.id = h.report_id WHERE h.object_id = OLD.id AND r.type <> 'WORKING') THEN
    RAISE EXCEPTION 'a finished report cites this item, so it is kept' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER item_kept_for_reports BEFORE UPDATE OF trashed_at, purged_at ON item FOR EACH ROW EXECUTE FUNCTION item_kept();

-- The words of the rules as 0.1.0 shipped them. An install that runs under them never stored the text, because it was the
-- shipped file, and that file now has one more line (retention.trash_days). Kept only where that edition was loaded.
INSERT INTO policy_text (sha256, body)
  SELECT v.sha256, t.body FROM (SELECT $policy$# The rules reports are held to. Every version and report records which edition of this file it was built under.
# Copy it, change the version, and load it with `correl8 policy load FILE` or on the Admin page.
# These numbers are working defaults chosen for this project. They are not a published standard.

version = "2027.1"

[retention]
possible_days = 90          # then listed for deletion, which a person confirms
sealed_days = 365           # a lock can be lengthened and never shortened
report_days = 1825
stale_claim_days = 180

[review]
self_review_after_hours = 24     # applies only when no real person is named

[caps]
no_independent_sources = 2       # independent sources needed for HIGH
self_claim = "LOW"               # the actor's own word about themselves
one_source = "MODERATE"
all_unsealed = "MODERATE"
open_contradiction = "MODERATE"
style_only = "LOW"
inference = "MODERATE"           # behaviour and ideology when inferred

[style]
minimum_words = 1000             # below this it declines
sufficient_words = 5000          # below this the result is marked provisional
minimum_background = 5           # unrelated writers needed before any comparison

# gate = [working, actor, attribution, stix]
#   "required"      must pass
#   "or_reason"     passes when assessed, or when "not assessed, because..." is recorded
#   "off"           not asked
[gates]
subject_basis        = ["required", "required", "required", "required"]
classification       = ["required", "required", "required", "required"]
primary_identifier   = ["required", "required", "required", "required"]
claims_graded        = ["off", "required", "required", "required"]
sealed_exhibit       = ["off", "required", "required", "off"]
accounts_reviewed    = ["off", "required", "required", "required"]
groups               = ["off", "or_reason", "or_reason", "off"]
typing_signature     = ["off", "or_reason", "or_reason", "off"]
behaviour            = ["off", "or_reason", "off", "off"]
ideology             = ["off", "or_reason", "off", "off"]
hypotheses           = ["off", "off", "required", "off"]
contradictions       = ["off", "required", "required", "required"]
exhibits_verified    = ["off", "required", "required", "off"]
reviewed             = ["off", "off", "required", "off"]

[gate_rules]
# Nobody can sign past these.
never_overridden = ["subject_basis", "classification", "exhibits_verified"]
$policy$::text AS body) t JOIN policy_version v ON v.sha256 = sha256(convert_to(t.body, 'UTF8'))
  ON CONFLICT DO NOTHING;
