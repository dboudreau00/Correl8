-- What a report says beside the words: who a message was forwarded from, and which explanations a version holds.

-- Null where nobody forwarded it, and in a chat read before this was kept.
ALTER TABLE chat_message ADD COLUMN forwarded_from text;

-- An explanation that is rejected, reworded or removed reaches the reports that give it, as a claim does (0013).
CREATE OR REPLACE FUNCTION version_ids(content jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 5000 AS $$
  SELECT ARRAY(SELECT DISTINCT i #>> '{}' FROM (
                 SELECT jsonb_path_query(content, '$.claims[*].id') AS i
                 UNION ALL SELECT jsonb_path_query(content, '$.claims[*].items[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.relationships[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.indicators[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.motivations[*].claim_id')
                 UNION ALL SELECT jsonb_path_query(content, '$.exhibits[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.fingerprints[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.comparisons[*].drawn_from[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.events[*].id')
                 UNION ALL SELECT jsonb_path_query(content, '$.hypotheses[*].id')) x
               WHERE jsonb_typeof(i) = 'string')
$$;
REINDEX INDEX version_holds_id;

-- A shared template is read by every account, so the recipient and the introduction are in one only when its author said so.
-- One from before was not asked about: it keeps its words, and nobody but its author is shown them.
ALTER TABLE report_template ADD COLUMN share_words boolean NOT NULL DEFAULT false;
ALTER TABLE report_template ADD CONSTRAINT shared_words_are_meant_to_be
  CHECK (NOT shared OR share_words OR recipient = '' AND introduction = '') NOT VALID;
