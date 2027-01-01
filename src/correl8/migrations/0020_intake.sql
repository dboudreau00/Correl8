-- Whose words a comparison read. An item can move, and a speaker can be named as somebody else, and then what was read no longer
-- says how the actor it was read for writes (style.theirs). Each entry is {who, item_id, account}: the profile it was read for,
-- and the speaker, '' for a text written by its subject. A comparison from before keeps what the ledger recorded, which has no speaker.
ALTER TABLE style_comparison ADD COLUMN sides jsonb NOT NULL DEFAULT '[]';
UPDATE style_comparison c SET sides = (
  SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('who', l.profile_id, 'item_id', i.value, 'account', NULL)), '[]')
    FROM ledger l CROSS JOIN LATERAL jsonb_array_elements_text(l.detail->'items') i
   WHERE l.object_id = c.id AND l.action = 'STYLE_COMPARED');

-- Items from one address count as one source, so each new one looks for the others. An address can be too long for a btree.
CREATE INDEX item_page ON item USING hash (source_url) WHERE source_url IS NOT NULL;
