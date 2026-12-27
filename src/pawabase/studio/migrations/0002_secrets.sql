-- what Studio says about a value functions read (fn.env), and the one it had before
CREATE TABLE studio.secrets (name text PRIMARY KEY, description text NOT NULL DEFAULT '', version int NOT NULL DEFAULT 1, previous bytea, updated_by text,
  rotated_at timestamptz NOT NULL DEFAULT now(), rotate_every_days int);
