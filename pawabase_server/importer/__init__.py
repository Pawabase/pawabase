"""Moving a whole project from Supabase or Appwrite into a Pawabase environment.

The person gives what the other platform needs to be read (a database URL and keys for Supabase; an endpoint, project id and
API key for Appwrite). From there everything is done here:

1. **Read** (``sources/``): tables, columns, keys, indexes and access rules; users with their password hashes, sign-in
   identities and second factors; teams; storage buckets, their rules and files; auth settings.
2. **Convert** (``fields.py``, ``rules_sql.py``, ``rules_appwrite.py``, ``passwords.py``): each into what Pawabase has. A
   rule that can't be said exactly is locked (service keys only) and listed for review, never opened up.
3. **Write as code** (``build.py``): the result is a set of ``.pwa`` files, added to the environment's own, so the plan,
   the deploy, rollback and later edits are the ones the Code view uses.
4. **Copy** (``transfer.py``): users, organizations, rows and files, after the definitions are deployed. Old ids are
   turned into Pawabase ids by a pure function (``keys.py``), so a reference is rewritten without a lookup table and a
   copy can be run again or picked up where it stopped.

``runs.py`` holds a migration's record and drives the steps; the job and the routes call it.
"""
