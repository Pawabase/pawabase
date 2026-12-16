"""Every setting the server reads, in one place.

Values come from ``PAWABASE_*`` environment variables and the ``.env`` file through :class:`sillo.config.Config`, so a missing required
secret fails at startup, not on the first request. There is one class because there is one process: the sections below group fields by
what they configure, not by which part of the server reads them.
"""

from __future__ import annotations

import os
from typing import Any, Literal

from sillo.config import Config

from pawabase_server.core.dburl import pooled

#: The connections Tortoise's Postgres client keeps at most per database when ``db_pool_max`` is not set.
DEFAULT_POOL_MAX = 5
#: The fewest connections per database a server process gets when several share the budget.
#: With several server processes, how long a connection to a project's database may sit unused before its process closes it.
DATA_IDLE_SECONDS = 60.0


class Settings(Config):
    """Configuration for one Pawabase installation.

    Core
        ``app_env`` is the deployment stage of the runtime itself, not of one of its environments. ``internal_secret`` signs service
        tokens and the context the edge attaches to a request; ``jwt_master_secret`` is the root from which each environment's user-token
        signing key is derived; ``master_key`` encrypts stored secrets (rotating it makes existing secrets unreadable, so back it up with
        the database). ``project_name`` is what this runtime calls itself: Studio's title, the title of each generated API's documentation
        and the name in emails to your users.

    Database
        ``database_url`` is the runtime's own database: environments, definitions, activity, users, sessions. ``db_generate_schemas``
        creates tables at startup, for tests and throwaway setups only; migrations own the schema otherwise. ``default_data_url`` is where
        an environment's Resource data lives when the developer has not configured a database (``{env}`` is substituted, so environments
        never share one). ``db_pool_min``/``db_pool_max`` bound the connections kept open (``0`` and a small maximum let an idle deployment
        hold none); ``db_statement_cache_size`` is asyncpg's prepared-statement cache (``0`` behind PgBouncer in transaction mode).

    Storage and mail
        ``storage_*`` describe the S3-compatible service every Pawabase bucket lives in as a key prefix. ``storage_driver`` empty means
        ``s3`` when ``storage_endpoint`` is set, else ``local``. ``storage_public_endpoint`` is where browsers reach it, for presigned URLs.
        ``mail_*`` is the SMTP service every environment sends through (an environment can use another with ``<ENV>_MAIL_*``); without a
        host mail is logged and not sent. ``sendly_*`` is Pawabase's own Sendly account: when ``sendly_key`` is set it is the default
        mail service instead, and SMTP stays as the fallback.

    Flows and jobs
        ``code_path`` is where mounted code (``policies.py``, ``transformers.py``, ``routes.py``) is read from. The queue worker and the scheduler are
        processes of their own, never tasks of the server: ``worker_mode`` is ``process`` (the default: ``serve`` starts and supervises
        them as child processes) or ``external`` (something else runs ``pawabase-server worker`` and ``pawabase-server scheduler``, as the
        compose files do). ``inline_worker`` and ``inline_scheduler`` put them inside the server process instead; off unless asked for,
        and meant for tests and throwaway runs.

    Server processes
        ``server_processes`` is how many processes ``serve`` runs behind the same ports (``0``: one per CPU the machine or container
        gives it). They act as one server through Redis (``core/cluster.py``): a change made through one is seen by the next request on
        any other, plan limits are counted across all of them, and Studio's inspection gathers from every one. More than one needs
        ``redis_url`` and PostgreSQL, and falls back to one otherwise. ``db_pool_max`` is then the server's budget per database,
        shared between the processes (each gets its share, at least three), so more processes do not mean more connections.

    Edge (the public entry point)
        ``cors_origins``, ``rate_limit``/``rate_window``, ``max_body_bytes``, ``hosts`` (which environment each hostname serves, as
        ``environment=host[|host...]`` pairs), ``trusted_proxies`` (who may vouch for a client's address through ``X-Forwarded-For``:
        ``private``, ``*``, empty, or CIDR ranges) and the quotas. ``country_header`` and ``geoip_database`` say where a request's
        country comes from, for the request history and Studio's map (``observability/geo.py``).

    Identity
        ``lockout_*`` is the failed sign-ins before a temporary lock; ``config_ttl`` is how long an environment's auth configuration and
        channel rules are cached. Passwords are hashed with bcrypt at the library's cost, and the hashing runs in a bounded set of worker
        threads, never on the event loop: ``auth_hash_workers`` is how many run at once in each server process (0: half the CPUs a
        process can use, at least one), and ``auth_hash_wait_seconds`` is how long a sign-in may wait for a free worker before the
        server answers 503 with a ``Retry-After`` instead of queueing for ever.

    Redis connections
        Every server process shares one pool of at most ``redis_pool_max`` connections per kind of client (raw and text) for all its
        Redis work (keys, cache, quotas, rate limits, cluster, captcha), whatever the number of limited routes. A call that finds the
        pool busy waits up to ``redis_pool_timeout`` seconds for a connection, then fails. ``redis_socket_timeout`` and
        ``redis_connect_timeout`` bound one command and one connect; ``redis_health_check_seconds`` checks an idle connection before use
        (0 turns it off). Size ``redis_pool_max`` so that processes times pool stays well under Redis's ``maxclients``.

    Realtime
        ``max_*`` and ``rate_*`` bound what one connection may do; ``presence_ttl``, ``heartbeat_interval`` and ``sweep_interval`` keep
        presence honest across instances.
    """

    # ── listeners ────────────────────────────────────────────────────────
    #: The public entry point: clients, the SDKs and the CLI connect here.
    host: str = "0.0.0.0"
    port: int = 8080
    #: The internal listener: the application without the edge, for the services that manage it (Studio). Requests carry service tokens;
    #: it is not for clients and must never be published. It binds the loopback by default; a container binds ``0.0.0.0`` on a private
    #: network.
    internal_host: str = "127.0.0.1"
    internal_port: int = 8001
    log_level: str = "info"
    #: Which peers uvicorn believes about ``X-Forwarded-*`` (the edge applies its own ``trusted_proxies`` on top).
    forwarded_allow_ips: str = "*"
    #: Uvicorn's event loop and HTTP parser. Docker defaults to uvloop + httptools; ``auto`` keeps Uvicorn's portable selection.
    http_loop: Literal["auto", "asyncio", "uvloop"] = "auto"
    http_protocol: Literal["auto", "h11", "httptools"] = "auto"
    #: Socket backlog and connection behaviour for both HTTP listeners. ``0`` means no application-level concurrency cap.
    http_backlog: int = 2048
    http_keep_alive: int = 10
    http_limit_concurrency: int = 0

    # ── core ─────────────────────────────────────────────────────────────
    app_env: Literal["local", "testing", "staging", "production"] = "local"
    debug: bool = False
    project_name: str = "Pawabase"
    public_url: str = "http://127.0.0.1:8080"
    #: Where the database connector's install scripts are fetched from (install.sh, install.ps1); empty means its GitHub repository.
    connector_install_url: str = ""
    public_gateway_url: str = "http://localhost:8080"

    internal_secret: str = "dev-internal-secret-change-me-please"
    jwt_master_secret: str = "dev-jwt-master-secret-change-me-please"

    # ── gateway fleet (horizontal replicas) ──────────────────────────────
    #: A stable id for this process in the gateway instance registry. Empty: one is generated at start-up (host + a short random
    #: suffix), which is right for a single long-lived container; an orchestrator that recreates containers under new names should
    #: set this to something it controls, so a replacement is recognised as a replacement, not a new, unrelated instance.
    gateway_instance_id: str = ""
    #: Which API plane this instance was placed on (an orchestration detail; empty when no plane assignment is needed).
    gateway_plane_id: str = ""
    #: Where this instance's public port is reached from the load balancer or from another host (``host:port``, or a Docker service
    #: name). Empty: derived from ``host``/``port``, right only when nothing else needs to reach this instance by name.
    gateway_public_host: str = ""
    #: A version string shown in the fleet view and used for staged rollouts (an image tag, a commit, anything the operator sets).
    gateway_version: str = ""
    #: How often a running instance renews its heartbeat.
    gateway_heartbeat_seconds: float = 10.0
    #: How long since the last heartbeat before an instance is treated as unhealthy (by Studio and by ``/health/ready``'s view of
    #: *other* instances; an instance's own readiness depends only on itself, never on this).
    gateway_stale_seconds: float = 30.0
    master_key: str = "dev-master-key-change-me-please-32bytes"

    redis_url: str = ""
    #: The JSON codec for responses, request bodies and everything the server reads or writes as JSON: ``auto`` (orjson, else ujson, else
    #: the standard library), or one of ``orjson``, ``ujson``, ``stdlib`` to force it. See ``core/jsonio.py``.
    json_backend: str = "auto"
    #: Connections one process may hold to Redis, per kind of client (raw and text). See "Redis connections" above.
    redis_pool_max: int = 40
    #: Seconds a call waits for a free connection when the pool is busy, before failing.
    redis_pool_timeout: float = 2.0
    #: Seconds one Redis command may take.
    redis_socket_timeout: float = 5.0
    #: Seconds to open a connection to Redis.
    redis_connect_timeout: float = 2.0
    #: Seconds of idleness after which a connection is checked before it is used again (0: never).
    redis_health_check_seconds: int = 30

    # ── database ─────────────────────────────────────────────────────────
    database_url: str = "postgres://pawabase:pawabase@127.0.0.1:5432/pawabase"
    db_generate_schemas: bool = False
    #: Bring the database up to date when the server starts (create the schema on an empty database, apply pending migrations on an
    #: existing one). Set ``PAWABASE_MIGRATE=false`` when something else owns the schema; the server then refuses to start on an empty one.
    migrate: bool = True
    default_data_url: str = "postgres://pawabase:pawabase@127.0.0.1:5432/pawabase"
    db_pool_min: int | None = None
    db_pool_max: int | None = None
    db_statement_cache_size: int | None = None
    query_timeout: float = 15.0
    #: How developer SQL (the Studio SQL console) reaches an environment that shares a Postgres database by
    #: schema. ``role``: as a login role per environment that can use its own schema and nothing else, so no statement reaches
    #: another environment or the platform's tables; SQL is refused when that role cannot be made. ``off``: as the platform's own
    #: user — only for a single-tenant install where everyone with SQL access may read every environment.
    sql_isolation: Literal["role", "off"] = "role"

    # ── storage ──────────────────────────────────────────────────────────
    storage_root: str = "storage/objects"
    storage_driver: str = ""
    storage_endpoint: str = ""
    storage_public_endpoint: str = ""
    storage_bucket: str = "pawabase"
    storage_region: str = "us-east-1"
    storage_access_key: str = ""
    storage_secret_key: str = ""
    storage_prefix: str = ""
    storage_path_style: bool = True

    # ── central database backups (backup/central.py) ─────────────────────
    #: One S3-compatible bucket that holds every project's database backups, apart from any project's own storage (in production, the
    #: Nobus object storage). Empty endpoint: central backups are off.
    backup_endpoint: str = ""
    backup_bucket: str = "pawabase-backups"
    backup_region: str = "us-east-1"
    backup_access_key: str = ""
    backup_secret_key: str = ""
    #: A folder inside the bucket, to share it with something else.
    backup_prefix: str = ""
    backup_path_style: bool = True
    #: Seal every backup (AES-256-GCM, a key per project derived from the master key) before it leaves the server.
    backup_encrypt: bool = True
    #: How often each project is backed up, how long backups are kept, and the fewest kept whatever their age.
    backup_interval_hours: int = 24
    backup_keep_days: int = 14
    backup_keep_last: int = 3
    #: The largest dump a backup takes. The upload goes up in 64 MB pieces, so this only guards the disk the dump and its sealed copy sit on.
    backup_max_bytes: int = 20 * 1024 * 1024 * 1024
    deployment_mirror: bool = True
    max_upload_bytes: int = 50 * 1024 * 1024

    # ── mail ─────────────────────────────────────────────────────────────
    mail_host: str = ""
    mail_port: int = 587
    mail_username: str = ""
    mail_password: str = ""
    mail_from: str = ""
    mail_reply_to: str = ""
    mail_use_ssl: bool | None = None
    mail_use_tls: bool | None = None
    mail_suppress: bool = False
    #: Pawabase's own Sendly account (https://sendlyai.com), the default sender for environments that bring no provider. With a key set,
    #: Pawabase mail goes out through Sendly and ``mail_*`` (SMTP) is only the fallback. ``sendly_from`` is the sender address: it must be
    #: on a domain verified in that account. ``sendly_webhook_secret`` is the signing secret of the webhook endpoint
    #: ``/hooks/v1/sendly`` (delivery, bounce and complaint events).
    sendly_key: str = ""
    sendly_from: str = ""
    sendly_base_url: str = "https://api.sendlyai.com"
    sendly_webhook_secret: str = ""
    sendly_timeout: float = 15.0

    # ── the builder (Pawabase's own AI that builds in Studio; builder/) ──
    #: Off until it is ready for people: Studio shows the builder as "still in development" and nothing runs. True opens it.
    builder_enabled: bool = False
    #: Pawa tasks an environment may keep (scheduled and looping together).
    pawa_tasks_max: int = 10
    #: Groq key for the builder. Empty switches the builder off.
    builder_groq_key: str = ""
    #: Groq models to use, best first; the next is tried when one is out of its per-minute tokens. (gpt-oss-20b was tried and
    #: writes tool calls out as text, so it isn't one of them.)
    builder_models: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b"

    # ── flows and jobs ────────────────────────────────────────
    code_path: str = "code"
    #: Comma-separated host names a flow's HTTP request may reach although they resolve to a private address.
    outbound_allow_hosts: str = ""
    inline_worker: bool = False
    inline_scheduler: bool = False
    #: Deliver changes captured by database triggers (a resource's ``capture``): events and realtime for writes made outside the API.
    change_capture: bool = True
    #: ``process``: ``serve`` runs the worker and the scheduler as supervised child processes. ``external``: it starts neither.
    worker_mode: str = "process"
    #: How many server processes ``serve`` runs behind the same ports; 0 is one per available CPU. More than one needs Redis and PostgreSQL.
    server_processes: int = 1
    #: Set by ``serve`` in each server process: its place among them (0 does the once-per-server work) and how many there are.
    process_index: int = 0
    process_count: int = 1
    #: Jobs a worker process runs at once.
    worker_concurrency: int = 4
    queue_prefix: str = "pawabase:queue:"
    #: Put this in front of every Redis channel, cache key and queue name, so runtimes can share one Redis without hearing each other.
    #: Empty keeps today's names. Set it to something unique per runtime when a Redis is shared.
    namespace: str = ""

    # ── projects ─────────────────────────────────────────────────────────
    #: The project a fresh installation starts with, and the one environments from before projects existed are attached to.
    default_project: str = "default"
    #: The database that project is bound to. Empty uses ``default_data_url``, which is where an installation's data already is.
    default_database_url: str = ""

    # ── Studio in the browser (Pawabase Cloud) ───────────────────────────
    #: The secret Pawabase Cloud signs Studio tokens with (HS256, ``aud=studio-api``, one project each): Cloud's
    #: ``POOL_<CODE>_STUDIO_SECRET`` for the pool this server serves. Empty: the public listener serves no ``/studio`` routes.
    studio_api_secret: str = ""
    #: The browser origins that may call ``/studio`` (comma-separated; ``*`` for any). The token is the credential, not a cookie.
    studio_origins: str = "*"

    # ── MCP (AI clients managing this installation) ─────────────────────
    #: Serve the Model Context Protocol at ``/mcp/v1`` (secret API keys) and
    #: over stdio (``pawabase-server mcp``). Off removes the HTTP endpoint.
    mcp_enabled: bool = True

    # ── runtime agent (Cloud-managed deployments only) ───────────────────
    #: Where this runtime's agent polls for provisioning jobs. Empty: no agent runs here.
    agent_url: str = ""
    #: Where on the control plane the agent's two calls (``agent.poll``, ``agent.report``) are served: Pawabase Cloud's actions.
    agent_path: str = "/rest/v1/x/cloud"
    agent_id: str = ""
    #: The control plane's publishable key, which its gateway asks of every call (it opens the door; the agent's signature is the credential).
    agent_api_key: str = ""
    agent_token: str = ""
    #: The runtime pool this agent serves. It only takes jobs assigned to it.
    agent_pool: str = ""
    agent_poll_seconds: float = 5.0
    #: Derives the passwords of managed project databases from their ids, so a job names a database without carrying a password.
    agent_secret_seed: str = ""

    # ── agent service (``pawabase-server agent serve``) ──────────────────
    #: The agent service: a Sillo application of its own that creates projects (their database, role, bucket and environments) and reports
    #: metrics. Callers hold an API key made with ``pawabase-server agent key create``. It shares this installation's database and settings.
    agent_service_host: str = "127.0.0.1"
    agent_service_port: int = 8090
    #: An administrator of the Postgres server projects' databases live on (it must be able to CREATE ROLE and CREATE DATABASE).
    agent_admin_database_url: str = ""
    #: The alias of that server in ``PAWABASE_AGENT_DATABASES`` (``{"data": "postgres://{role}:{password}@host:5432/{database}"}``).
    agent_database_host: str = "data"
    #: An S3 key that can create and delete buckets; empty means the ``storage_*`` settings.
    agent_s3_endpoint: str = ""
    agent_s3_access_key: str = ""
    agent_s3_secret_key: str = ""
    agent_s3_region: str = ""
    #: The environment every new project starts with.
    agent_default_environment: str = "development"
    #: Let the agent create a project whose database and storage live elsewhere (a dedicated server Pawabase Cloud made for it): the
    #: caller then sends the project's database address and S3 settings, which are sealed with this installation's key. Off: every
    #: project's database and bucket are made on this plane's own data servers, as always.
    agent_allow_external_data: bool = False
    #: A project made with its own database keeps its platform data there too (environments, users, keys, activity: db.tenancy),
    #: instead of in the installation's database.
    agent_platform_in_project: bool = False
    request_retention_days: int = 14
    #: Days a guest account (anonymous sign-in) that nobody has used is kept before it is removed; 0 keeps guests for ever.
    anonymous_retention_days: int = 30
    #: Seconds a loaded environment (and which release an API version serves) is trusted before the database is asked again. A change made
    #: through this server applies at once; one made by another process within this many seconds. 0 asks on every request.
    env_state_ttl: float = 1.0
    #: Unused. Kept so an existing configuration still loads.
    firewall_country_header: str = ""
    #: Days firewall events are kept.
    firewall_event_retention_days: int = 14
    #: Days the management audit log keeps an entry; 0 keeps everything. Purged once a day by the leading scheduler.
    audit_retention_days: int = 365
    #: Days each other kind of log is kept when the project's plan doesn't say; 0 keeps it for ever. A plan's limit of the same name wins
    #: (``observability/retention.py``).
    login_event_retention_days: int = 0
    flow_run_retention_days: int = 0
    event_log_retention_days: int = 0
    webhook_delivery_retention_days: int = 0
    job_run_retention_days: int = 0
    mail_log_retention_days: int = 0
    alarm_event_retention_days: int = 0
    #: How often flow run records are written, in seconds. They gather in memory and go to the database in one batch.
    #: ``0`` writes each record before the request returns.
    record_buffer_seconds: float = 0.5

    # ── edge ─────────────────────────────────────────────────────────────
    #: ``*`` lets any origin call the data plane. Browser clients send keys and tokens in headers, never cookies, so this is the usual
    #: setting for a backend-as-a-service. Environments narrow it per publishable key with ``settings.cors_origins``.
    cors_origins: str = "*"
    key_cache_ttl: int = 30
    #: Seconds a resolved key may still be used when it cannot be re-checked.
    key_stale_ttl: int = 60
    #: Seconds this process remembers a resolved key before asking the shared cache again (one Redis round trip per request saved).
    #: A revoked key is refused at most this long later; 0 asks every request.
    key_local_ttl: float = 1.0
    rate_limit: int = 600
    rate_window: int = 60
    max_body_bytes: int = 100 * 1024 * 1024
    hosts: str = ""
    trusted_proxies: str = "private"
    #: Proxies between the edge and the open internet (a load balancer is 1). The caller's address, as handed to flows, is the entry
    #: ``trusted_proxy_hops`` places from the right of ``X-Forwarded-For``.
    trusted_proxy_hops: int = 0
    #: A header a CDN or load balancer in front writes with the caller's country (``cf-ipcountry`` behind Cloudflare,
    #: ``cloudfront-viewer-country``, ``x-vercel-ip-country``). Believed only from a trusted proxy. Empty: no header is read.
    country_header: str = ""
    #: Path to a country database in ``.mmdb`` format (MaxMind GeoLite2 Country, DB-IP Country Lite, IPinfo Lite), used when no
    #: header says. Needs the ``maxminddb`` package (the ``geo`` extra). Empty: requests are located only by the header.
    geoip_database: str = ""
    #: Methods the edge accepts; anything else is answered 405.
    allowed_methods: str = "GET,HEAD,POST,PUT,PATCH,DELETE,OPTIONS"
    #: Seconds between status-page probes of the components; ``0`` turns probing off.
    status_probe_interval: float = 300
    #: Seconds between refreshes of the verified custom domains; ``0`` turns it off.
    domain_refresh_interval: float = 30
    daily_request_limit: int = 0
    monthly_request_limit: int = 0
    request_quota_reservation: int = 64
    max_active_connections: int = 0
    max_users: int = 0
    max_environments: int = 0
    max_api_keys_per_environment: int = 0

    # ── identity ─────────────────────────────────────────────────────────
    lockout_threshold: int = 10
    #: Password hashes (bcrypt) a server process runs at once, each in its own thread. 0: half the CPUs it can use, at least one.
    auth_hash_workers: int = 0
    #: Seconds a sign-in waits for a free hashing worker before the server answers 503 (Retry-After) instead.
    auth_hash_wait_seconds: float = 10.0
    lockout_minutes: int = 15
    config_ttl: int = 10

    # ── realtime ─────────────────────────────────────────────────────────
    max_channels: int = 100
    #: Live queries one connection may hold open, and how long a burst of writes is gathered before they are re-run.
    max_live_queries: int = 25
    live_query_debounce: float = 0.1
    max_message_bytes: int = 64 * 1024
    max_payload_bytes: int = 32 * 1024
    max_presence_bytes: int = 2 * 1024
    max_history: int = 1000
    history_bytes: int = 256 * 1024
    #: Default retention for a durable channel's messages when its own rule doesn't set one. 0 keeps them forever.
    realtime_retention_seconds: int = 7 * 24 * 3600
    stale_config_ttl: int = 300
    idle_timeout: float = 300.0
    max_connections_per_env: int = 0
    max_connections_per_identity: int = 20
    rate_per_second: float = 20.0
    rate_burst: int = 40
    abuse_strikes: int = 5
    presence_ttl: float = 45.0
    heartbeat_interval: float = 10.0
    sweep_interval: float = 15.0
    forward_queue_size: int = 1000
    drain_grace: float = 5.0

    class Env:
        env_prefix = "PAWABASE_"

    def model_post_init(self, context: Any) -> None:
        super().model_post_init(context)
        # The Cloud dashboard names the same SMTP service MAIL_SMTP_HOST, MAIL_SMTP_USER, MAIL_STARTTLS…: accepted here too, so one
        # set of values serves both. PAWABASE_MAIL_* wins when both are set.
        env = os.environ
        if self.mail_host or not env.get("MAIL_SMTP_HOST"):
            return
        yes = ("1", "true", "yes", "on")
        self.mail_host = env["MAIL_SMTP_HOST"].strip()
        if env.get("MAIL_SMTP_PORT", "").strip().isdigit():
            self.mail_port = int(env["MAIL_SMTP_PORT"])
        self.mail_username = self.mail_username or env.get("MAIL_SMTP_USER", "").strip()
        self.mail_password = self.mail_password or env.get("MAIL_SMTP_PASSWORD", "")
        self.mail_from = self.mail_from or env.get("MAIL_FROM", "").strip()
        if self.mail_use_tls is None and env.get("MAIL_STARTTLS"):
            self.mail_use_tls = env["MAIL_STARTTLS"].strip().lower() in yes
        if self.mail_use_ssl is None and env.get("MAIL_SSL"):
            self.mail_use_ssl = env["MAIL_SSL"].strip().lower() in yes

    # ── derived values ───────────────────────────────────────────────────

    def tuned(self, url: str, *, data: bool = False) -> str:
        """*url* with this deployment's pool settings applied (Postgres only).

        With several server processes the pool size is the server's budget per database, shared out between them: each process gets
        its share (at least one connection), instead of every
        process opening a full pool and the server multiplying its connections by the number of processes.
        """
        minimum, maximum = self.pool_bounds() or (self.db_pool_min, self.db_pool_max)
        idle = None
        if data:
            # A project's database (*data*): a plane serves many, and every process (each server process, each worker, the scheduler,
            # the agent) would otherwise hold a connection open to each one it has touched, forever, until Postgres runs out of
            # slots. A quiet project holds none; the first request after a pause opens one.
            minimum = self.db_pool_min if self.db_pool_min is not None else 0
            idle = DATA_IDLE_SECONDS
        return pooled(
            url,
            minimum=minimum,
            maximum=maximum,
            statement_cache=self.db_statement_cache_size,
            idle_seconds=idle,
        )

    def pool_bounds(self) -> tuple[int, int] | None:
        """``(minimum, maximum)`` connections per database for this process, or ``None`` to leave the drivers' defaults."""
        minimum, maximum = self.db_pool_min, self.db_pool_max
        if self.process_count > 1:
            # The budget is the most connections the whole server may hold per database; it is divided, never multiplied. Unset, it
            # grows with the processes (two each) so that none is starved. A set budget is respected: one connection per process at least.
            budget = (
                maximum if maximum is not None else max(DEFAULT_POOL_MAX, 2 * self.process_count)
            )
            maximum = max(1, budget // self.process_count)
            return (min(minimum, maximum) if minimum is not None else 1), maximum
        if minimum is None and maximum is None:
            return None
        if maximum is None:
            maximum = max(minimum, DEFAULT_POOL_MAX)
        if minimum is None:
            minimum = min(1, maximum)
        return minimum, maximum

    def origins(self) -> list[str]:
        """The CORS origins as a list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def default_storage(self) -> dict[str, object]:
        """The platform's default storage, as an environment ``infra.storage`` block.

        An environment that configures its own storage never sees this; one that does not gets it, so file storage works on a fresh
        install with no setup.
        """
        driver = self.storage_driver or ("s3" if self.storage_endpoint else "local")
        if driver != "s3":
            return {"driver": driver}
        return {
            "driver": "s3",
            "endpoint": self.storage_endpoint,
            "public_endpoint": self.storage_public_endpoint,
            "bucket": self.storage_bucket,
            "region": self.storage_region,
            "access_key": self.storage_access_key,
            "secret_key": self.storage_secret_key,
            "prefix": self.storage_prefix,
            "path_style": self.storage_path_style,
        }

    def validate_for_production(self) -> list[str]:
        """Name every development default still in place; the server refuses to start in production while any exist."""
        problems = []
        if self.worker_mode not in ("process", "external"):
            problems.append("PAWABASE_WORKER_MODE must be 'process' or 'external'")
        for field in ("internal_secret", "jwt_master_secret", "master_key"):
            value = getattr(self, field)
            if value.startswith("dev-") or len(value) < 32:
                problems.append(
                    f"PAWABASE_{field.upper()} must be set to a random value of 32+ characters"
                )
        return problems
