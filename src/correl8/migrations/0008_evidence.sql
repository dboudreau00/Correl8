-- What the evidence routes look up by: an item from its stored file, and the items that count as one source.

CREATE INDEX ON item (blob_id);
CREATE INDEX ON item (origin_group);
CREATE INDEX ON item (created_at DESC);
