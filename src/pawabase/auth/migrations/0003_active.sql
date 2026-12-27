-- Who was signed in in a month. Someone who is deleted later still was
CREATE TABLE auth.active (month date NOT NULL, user_id text NOT NULL, PRIMARY KEY (month, user_id));
INSERT INTO auth.active SELECT DISTINCT date_trunc('month', now() AT TIME ZONE 'UTC')::date, user_id FROM auth.sessions
WHERE refreshed_at >= date_trunc('month', now(), 'UTC') ON CONFLICT DO NOTHING;
