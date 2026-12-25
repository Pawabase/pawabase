#!/bin/sh
# Prints the SQL that gives the mail service its database role and schema, one statement a line. Safe to run again. It is run on a new database
# and on every start of an existing one, so a project made before mail was a service of its own gets them too, with the mail it already had
# (its tables were in the control schema). Prints nothing without MAIL_DB_PASSWORD: that project has no mail service.
[ -n "${MAIL_DB_PASSWORD:-}" ] || exit 0
cat <<SQL
DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mail') THEN CREATE ROLE mail; END IF; END \$\$;
ALTER ROLE mail LOGIN PASSWORD '$MAIL_DB_PASSWORD';
GRANT CONNECT ON DATABASE pawabase TO mail;
CREATE SCHEMA IF NOT EXISTS mail AUTHORIZATION mail;
GRANT USAGE ON SCHEMA meta TO mail;
GRANT SELECT ON ALL TABLES IN SCHEMA meta TO mail;
ALTER DEFAULT PRIVILEGES FOR ROLE tablo IN SCHEMA meta GRANT SELECT ON TABLES TO mail;
ALTER DEFAULT PRIVILEGES FOR ROLE idhub IN SCHEMA meta GRANT SELECT ON TABLES TO mail;
ALTER ROLE mail IN DATABASE pawabase SET search_path = mail, meta, public;
DO \$\$ DECLARE t text; BEGIN FOR t IN SELECT c.relname FROM pg_class c WHERE c.relnamespace = to_regnamespace('control') AND c.relkind = 'r' AND c.relname LIKE 'pb\_mail\_%' AND to_regclass('mail.' || c.relname) IS NULL LOOP EXECUTE format('ALTER TABLE control.%I SET SCHEMA mail', t); EXECUTE format('ALTER TABLE mail.%I OWNER TO mail', t); END LOOP; END \$\$;
SQL
