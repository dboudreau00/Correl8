-- How an actor or a group presents itself: avatars, logos, banners, thread designs, advertisements and site looks. Each is an
-- ordinary picture among the evidence with a kind of its own, so everything that holds for evidence holds for it. item_guard
-- stays as it was: what a sealed picture shows is an analyst's label, not part of what was sealed.

ALTER TABLE item
  ADD COLUMN branding text CONSTRAINT branding_kind CHECK (branding IN ('AVATAR', 'LOGO', 'BANNER', 'THREAD', 'ADVERT', 'SITE', 'OTHER')),
  -- The reader's 64-bit difference hash of a picture, by which two are compared (branding.py).
  ADD COLUMN dhash bigint,
  ADD CONSTRAINT branding_is_a_picture CHECK (branding IS NULL OR kind = 'IMAGE');

CREATE INDEX item_branding ON item (profile_id, branding) WHERE branding IS NOT NULL;
-- No index finds near hashes, so every picture is looked at. This one lets that happen without reading the items themselves.
CREATE INDEX item_dhash ON item (dhash) INCLUDE (id) WHERE dhash IS NOT NULL;

UPDATE item SET dhash = ('x' || (derived->>'dhash'))::bit(64)::bigint
 WHERE kind = 'IMAGE' AND purged_at IS NULL AND derived->>'dhash' ~ '^[0-9a-f]{16}$';

-- Checks that wait for the commit are asked now, so that a later file may still change the table.
SET CONSTRAINTS ALL IMMEDIATE;
SET CONSTRAINTS ALL DEFERRED;
