-- A saved view belongs to one of the two lists, actors or groups.
ALTER TABLE saved_view ADD COLUMN kind text NOT NULL DEFAULT 'INDIVIDUAL' CHECK (kind IN ('INDIVIDUAL', 'GROUP'));
