-- Lines of a pasted crew list that no person was read from, so that the one who reviews it sees them and can put them right.
ALTER TABLE import_batch ADD COLUMN unread jsonb NOT NULL DEFAULT '[]';

-- Who put the first steps on Home away. What is done and what is left is worked out from the data each time.
CREATE TABLE first_steps_hidden (
  user_id   uuid PRIMARY KEY REFERENCES app_user,
  hidden_at timestamptz NOT NULL DEFAULT now()
);
