-- The claim behind a relationship no longer names the profile at the other end. The readers of the one page are not the
-- readers of the other, and who may open a profile can change after the claim was written. The name is now read from the
-- relationship, by whoever may see both ends (groups.named, whose words these are). Claims written before are put the same way.
UPDATE claim c
   SET value = CASE o.kind WHEN 'GROUP' THEN 'A group with a profile of its own' ELSE 'An actor with a profile of their own' END
  FROM relationship r, profile o
 WHERE r.claim_id = c.id AND c.section = 'GROUPS'
   AND o.id = CASE WHEN r.source_id = c.profile_id THEN r.target_id ELSE r.source_id END
   AND (strpos(c.value, o.display_name) > 0
        OR strpos(c.value, CASE WHEN r.source_id = c.profile_id THEN r.target_name ELSE r.source_name END) > 0);

-- The check on graded claims waits for the commit. Ask it now, so that a later file may still change the table.
SET CONSTRAINTS ALL IMMEDIATE;
SET CONSTRAINTS ALL DEFERRED;
