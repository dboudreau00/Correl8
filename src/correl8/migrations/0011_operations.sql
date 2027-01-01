-- Operations: the daily check of locked files, and the words of each rules edition.

-- When each locked file was last re-hashed, so the daily sample works its way round all of them.
CREATE TABLE integrity_check (
  blob_id    uuid PRIMARY KEY REFERENCES blob,
  checked_at timestamptz NOT NULL DEFAULT now()
);

-- policy_version keeps the parsed rules. Settings shows the file as it was written.
CREATE TABLE policy_text (
  sha256 bytea PRIMARY KEY REFERENCES policy_version (sha256),
  body   text NOT NULL,
  CHECK (sha256 = sha256(convert_to(body, 'UTF8')))
);
CREATE TRIGGER policy_text_permanent BEFORE UPDATE OR DELETE ON policy_text FOR EACH ROW EXECUTE FUNCTION refuse_change();
