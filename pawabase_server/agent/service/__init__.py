"""The agent service: a Sillo application of its own that manages this installation's projects and reports how it is doing.

It is not part of the request path of the runtime: clients, SDKs and Studio never go through it. Pawabase Cloud (or an operator's own
tooling) calls it with an API key made on the command line (``pawabase-server agent key create``) to create and remove projects, each with its
own Postgres role and database, its own bucket and its environments, and to read metrics: projects, resource use, error rates, failures and
jobs. It shares the installation's database and settings and runs as its own process (``pawabase-server agent serve``, one container).
"""
