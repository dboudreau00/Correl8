-- Which finished versions hold a claim, an exhibit or an event, asked each time one of them changes (claims.supersede).

-- Its stated cost is that of unpacking a version, without which the planner reads every one instead of the index.
CREATE FUNCTION version_ids(content jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 5000 AS $$
  SELECT ARRAY(SELECT DISTINCT i #>> '{}' FROM (
                 SELECT jsonb_path_query(content, '$.claims[*].id') AS i
                 UNION ALL SELECT jsonb_path_query(content, '$.claims[*].items[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.relationships[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.indicators[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.motivations[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.exhibits[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.fingerprints[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.comparisons[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.events[*].id')) x
               WHERE jsonb_typeof(i) = 'string')
$$;
CREATE INDEX version_holds_id ON profile_version USING gin (version_ids(content));

-- The reason on a report is read by everybody who may list it, and it used to quote the claim.
UPDATE report SET superseded_reason = 'A claim in this version changed.' WHERE superseded_at IS NOT NULL;

-- Withdrawing a claim takes back the indicator or motivation it was made for.
UPDATE indicator d SET removed_at = c.withdrawn_at FROM claim c WHERE c.id = d.claim_id AND c.withdrawn_at IS NOT NULL AND d.removed_at IS NULL;
UPDATE motivation m SET removed_at = c.withdrawn_at FROM claim c WHERE c.id = m.claim_id AND c.withdrawn_at IS NOT NULL AND m.removed_at IS NULL;

-- Rule 6 under a hypothesis as under a claim: what Correl8 exported says nothing for or against one.
DELETE FROM hypothesis_item h USING item i WHERE i.id = h.item_id AND i.origin = 'CORREL8_EXPORT';
CREATE FUNCTION weighed_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM item WHERE id = NEW.item_id AND origin = 'CORREL8_EXPORT') THEN
    RAISE EXCEPTION 'material exported by Correl8 cannot speak for or against a hypothesis' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER weighed_guarded BEFORE INSERT OR UPDATE ON hypothesis_item FOR EACH ROW EXECUTE FUNCTION weighed_guard();
