-- What the roles may do beyond their own schema. Runs on a new database and again on every start of an existing one, so each line must be safe to repeat and stand alone.
-- SQL a person writes in Studio runs as a role of its own, which tablo makes the first time (apps/tablo/tablo/engine/isolation.py). tablo can manage only the roles it made.
ALTER ROLE tablo CREATEROLE;
GRANT CONNECT ON DATABASE pawabase TO tablo WITH GRANT OPTION;
