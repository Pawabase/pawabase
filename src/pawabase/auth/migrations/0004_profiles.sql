-- A number people may sign in with. Kept as digits, with a plus when it was given with one
ALTER TABLE auth.users ADD COLUMN phone text;
CREATE UNIQUE INDEX users_phone ON auth.users (phone) WHERE phone IS NOT NULL;

-- Passwords someone had before, so that they do not go back to one
CREATE TABLE auth.old_passwords (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE,
  hash text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX old_passwords_user ON auth.old_passwords (user_id, id DESC);
