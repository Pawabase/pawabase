# The API plane's controls. On the server:  cd /opt/pawabase && make help
# Installed by every deploy; nothing here changes the plane's version (a deploy does that).
SHELL := /bin/bash
PROJECT := $(shell cat .deploy/project 2>/dev/null || echo pawabase)
COMPOSE := docker compose -p $(PROJECT) -f docker-compose.yml --env-file .env --env-file .deploy/image.env --env-file .deploy/slots.env
NAME    ?= cloud
SERVICE ?= agent
.DEFAULT_GOAL := help

.PHONY: help
help: ## this list
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

.PHONY: status ps logs health slot
status: slot ps health ## everything at a glance
ps: ## the containers
	@$(COMPOSE) ps
logs: ## follow a service's log: make logs SERVICE=worker  (agent, worker, scheduler, edge, gateway-blue, gateway-green)
	@$(COMPOSE) logs -f --tail 100 $(SERVICE)
health: ## do the gateway and the agent answer?
	@printf 'gateway: '; curl -s -m 5 http://127.0.0.1:8080/health/ready || printf 'NO ANSWER'; echo
	@printf 'agent:   '; curl -s -m 5 http://127.0.0.1:8090/health || printf 'NO ANSWER'; echo
slot: ## which release is live, and in which slot (blue/green)
	@echo "release: $$(cat .deploy/current 2>/dev/null || echo none)   slot: $$(cat .deploy/slot 2>/dev/null || echo none)"

# `exec` starts a new process that does not go through the container's start-up script, so the data server's certificate has to be named again
AGENT_CLI = $(COMPOSE) exec -T agent sh -c '[ -f /tmp/ca-bundle.pem ] && export SSL_CERT_FILE=/tmp/ca-bundle.pem; exec python -m pawabase_server agent "$$@"' agent

.PHONY: agent-key agent-keys agent-revoke agent-check agent-credentials
agent-key: ## make an API key for Pawabase Cloud (shown ONCE, copy it): make agent-key [NAME=cloud]
	@$(AGENT_CLI) key create $(NAME)
agent-keys: ## list the agent's keys
	@$(AGENT_CLI) key list
agent-revoke: ## revoke a key: make agent-revoke REF=<id>
	@test -n "$(REF)" || { echo "REF is required (see make agent-keys)"; exit 1; }
	@$(AGENT_CLI) key revoke $(REF)
agent-check: ## can the agent reach the database and storage?
	@$(AGENT_CLI) check
agent-credentials: ## the Studio secret to give Pawabase Cloud (printed here once, on request)
	@grep '^PAWABASE_STUDIO_API_SECRET=' .env | sed 's/^PAWABASE_STUDIO_API_SECRET=/studio_secret: /'

# Sonar: a terminal app that follows failures across the platform. It runs inside the agent's container (the image ships it) and reads the
# agent's traces API with a read-only key kept in .deploy/sonar.key, made the first time.
SONAR_KEY_FILE := .deploy/sonar.key

.PHONY: sonar sonar-key
sonar: ## Sonar: every failure across the platform, live, and the full trace behind any one (q quits)  [PROJECT=slug] [TRACE=ref]
	@test -s $(SONAR_KEY_FILE) || $(MAKE) --no-print-directory sonar-key
	@$(COMPOSE) exec -e SONAR_KEY="$$(cat $(SONAR_KEY_FILE))" -e SONAR_URL=http://127.0.0.1:8090 agent \
	  python -m pawabase_sonar $(if $(PROJECT),--project $(PROJECT)) $(if $(TRACE),--trace $(TRACE))
sonar-key: ## make (or remake) the read-only key Sonar uses, kept in .deploy/sonar.key (revoke an old one: make agent-keys, agent-revoke)
	@mkdir -p .deploy; umask 077; \
	  $(AGENT_CLI) --json key create sonar --role read | grep -o '"key": *"pbag_[^"]*"' | sed 's/.*"\(pbag_[^"]*\)"/\1/' > $(SONAR_KEY_FILE).new; \
	  if test -s $(SONAR_KEY_FILE).new; then mv $(SONAR_KEY_FILE).new $(SONAR_KEY_FILE); echo "made a read-only key for Sonar in $(SONAR_KEY_FILE)"; \
	  else rm -f $(SONAR_KEY_FILE).new; echo "could not make a key: is the agent running? (make health)"; exit 1; fi

.PHONY: restart-agent
restart-agent: ## restart the agent
	@$(COMPOSE) restart agent

# ── deploy by hand ───────────────────────────────────────────────────────────
# A release straight from GitHub, with no CI: the tag is fetched through this server's deploy key (the `github-pawabase` entry in ~/.ssh/config),
# built here, and moved over blue/green by deploy-plane.sh, exactly as the automated deploy does. This server's .env is kept as it is.
GIT_URL ?= github-pawabase:Pawabase/pawabase.git
REPO    ?= Pawabase/pawabase
WORKERS ?= 2

.PHONY: deploy rollback history
deploy: ## deploy a release: make deploy TAG=v0.14.0  [WORKERS=2] [ARGS=--dry-run]
	@test -n "$(TAG)" || { echo "TAG is required: make deploy TAG=v0.14.0  (releases: https://github.com/$(REPO)/releases)"; exit 1; }
	@set -euo pipefail; \
	 bundle=.deploy/incoming/manual-$(TAG)-$$(date -u +%Y%m%d%H%M%S); mkdir -p -m 700 "$$bundle"; \
	 echo "==> fetching $(TAG)"; \
	 git clone -q --depth 1 --filter=blob:none --sparse --branch "$(TAG)" "$(GIT_URL)" "$$bundle/src" \
	   || { echo "could not fetch $(TAG) from $(GIT_URL): does the tag exist, and does 'ssh -T github-pawabase' work?"; exit 1; }; \
	 git -C "$$bundle/src" sparse-checkout set deploy/remote; \
	 cp "$$bundle/src/deploy/remote/deploy-plane.sh" "$$bundle/src/deploy/remote/docker-compose.yml" "$$bundle/src/deploy/remote/Makefile" "$$bundle/"; \
	 cp .env "$$bundle/.env"; \
	 echo "==> deploying $(TAG) (running now: $$(cat .deploy/current 2>/dev/null || echo none))"; \
	 bash "$$bundle/deploy-plane.sh" --repo "$(REPO)" --git-url "$(GIT_URL)" --tag "$(TAG)" --image pawabase --dir "$(CURDIR)" \
	   --bundle "$$bundle" --project "$(PROJECT)" --workers "$(WORKERS)" --prune-cache $(ARGS)
rollback: ## deploy the release that ran before this one
	@prev=$$(sed -n 's/.*(was \(.*\))$$/\1/p' .deploy/history 2>/dev/null | tail -1); \
	 if [ -z "$$prev" ] || [ "$$prev" = none ]; then echo "no earlier release recorded in .deploy/history"; exit 1; fi; \
	 echo "==> rolling back to $$prev"; $(MAKE) --no-print-directory deploy TAG="$$prev"
history: ## every release deployed here, oldest first
	@cat .deploy/history 2>/dev/null || echo "no deploys recorded yet"

# ── moving the plane's data while it keeps running (pawabase-server plane …) ─────
# Credentials go in a file only this user can read (MOVE_ENV, default .move.env), never on the command line:
#   PLANE_FROM_ADMIN_URL=postgres://pawabase_admin:…@10.0.0.10:5432/postgres   a superuser on the old Postgres, direct (not PgBouncer)
#   PLANE_TO_ADMIN_URL=postgres://pawabase_admin:…@10.0.0.20:5432/postgres     a superuser on the new Postgres, direct
#   PLANE_REACH_URL=…                     optional: how the NEW Postgres reaches the old one, when not at PLANE_FROM_ADMIN_URL's address
#   PLANE_TO_S3_ENDPOINT=…  PLANE_TO_S3_ACCESS_KEY=…  PLANE_TO_S3_SECRET_KEY=…  [PLANE_TO_S3_REGION PLANE_TO_S3_PATH_STYLE PLANE_TO_S3_PUBLIC_ENDPOINT]
#   PLANE_TO_APP_URL=postgres://role:…@host:6432/db   a project move (optional), or a new project's own database
MOVE_ENV ?= .move.env
MOVE_VARS := PLANE_FROM_ADMIN_URL PLANE_TO_ADMIN_URL PLANE_REACH_URL PLANE_TO_APP_URL \
             PLANE_TO_S3_ENDPOINT PLANE_TO_S3_ACCESS_KEY PLANE_TO_S3_SECRET_KEY PLANE_TO_S3_REGION PLANE_TO_S3_PATH_STYLE PLANE_TO_S3_PUBLIC_ENDPOINT \
             PLANE_FROM_S3_ENDPOINT PLANE_FROM_S3_ACCESS_KEY PLANE_FROM_S3_SECRET_KEY PLANE_FROM_S3_REGION PLANE_FROM_S3_PATH_STYLE
# load the credentials into this shell; PLANE then runs `pawabase-server plane …` in the live agent container with them passed through
MOVE_LOAD = test -f "$(MOVE_ENV)" || { echo "no $(MOVE_ENV): put the move's credentials there first (see make help-move)"; exit 1; }; \
            chmod 600 "$(MOVE_ENV)"; set -a; . "$(abspath $(MOVE_ENV))"; set +a
PLANE = $(COMPOSE) exec -T $(foreach v,$(MOVE_VARS),-e $(v)) agent sh -c '[ -f /tmp/ca-bundle.pem ] && export SSL_CERT_FILE=/tmp/ca-bundle.pem; exec python -m pawabase_server plane "$$@"' plane
# a value from this plane's .env (quotes removed)
ENV_GET = get() { sed -n "s/^$$1=//p" .env | tail -1 | sed -e 's/^"\(.*\)"$$/\1/' -e "s/^'\(.*\)'$$/\1/"; }
# redeploy the release that is live so the plane reads its edited .env: blue/green, nothing stops
REDEPLOY = $(MAKE) --no-print-directory deploy TAG="$$(cat .deploy/current)"
DB_ARGS = $(if $(DATABASES),--databases $(DATABASES))
PORT_ARGS = $(foreach p,$(PORTS),--port $(p))
NEED_PROJECT = test -n "$(PROJECT)" || { echo "PROJECT is required: make $@ PROJECT=<slug>"; exit 1; }

.PHONY: help-move move-inventory move-db-check move-db-start move-db-status move-db-refresh move-db-verify move-db-switch move-db-abort \
        move-storage-check move-storage-sync move-storage-verify move-storage-switch \
        project-db-where project-db-start project-db-status project-db-verify project-db-switch project-db-abort project-new
help-move: ## how a move goes, step by step
	@printf '%s\n' \
	 'Databases (no downtime: logical replication from the old Postgres to the new one)' \
	 '  0. the old Postgres needs wal_level=logical once; move-db-check says so (a restart of a few seconds)' \
	 '  1. make move-db-check   2. make move-db-start   3. make move-db-status  (until every database is "following")' \
	 '  4. make move-db-switch [PORTS="5432:5432 6432:6432"]   sequences, .env, redeploy the live release, rebind projects, finish' \
	 '  tables or columns made during the move: make move-db-refresh.   Give up before switching: make move-db-abort' \
	 'Storage: make move-storage-check, make move-storage-sync (as often as you like), then make move-storage-switch' \
	 'One project: make project-db-where PROJECT=shop, then project-db-start, project-db-status, project-db-switch' \
	 'A new project with its own database: make project-new NAME="Acme" SLUG=acme  (PLANE_TO_APP_URL in $(MOVE_ENV))' \
	 'Credentials: $(MOVE_ENV); the comment above these targets in this Makefile lists them'
move-inventory: ## what the plane uses now: databases, project bindings, buckets
	@$(MOVE_LOAD); $(PLANE) inventory
move-db-check: ## can the plane's databases move? (both servers, wal_level, slots, pgvector)  [DATABASES=a,b]
	@$(MOVE_LOAD); $(PLANE) db check $(DB_ARGS)
move-db-start: ## start copying the plane's databases to the new server; the plane keeps running
	@$(MOVE_LOAD); $(PLANE) db start $(DB_ARGS)
move-db-status: ## how far the copy has got
	@$(MOVE_LOAD); $(PLANE) db status $(DB_ARGS)
move-db-refresh: ## bring over tables and columns made since the move started
	@$(MOVE_LOAD); $(PLANE) db refresh $(DB_ARGS)
move-db-verify: ## exact row counts on both servers
	@$(MOVE_LOAD); $(PLANE) db verify $(DB_ARGS)
move-db-switch: ## point the plane at the new database server, without stopping it  [PORTS="OLD:NEW …"]
	@set -euo pipefail; $(MOVE_LOAD); $(ENV_GET); \
	 if [ -z "$${PLANE_FROM_ADMIN_URL:-}" ]; then export PLANE_FROM_ADMIN_URL="$$(get PAWABASE_AGENT_ADMIN_DATABASE_URL)"; fi; \
	 $(PLANE) db ready $(DB_ARGS) || { echo "not ready to switch (see above): wait, or make move-db-refresh"; exit 1; }; \
	 $(PLANE) db sequences $(DB_ARGS); \
	 stamp=$$(date -u +%Y%m%d%H%M%S); cp -p .env ".env.before-db-move-$$stamp"; \
	 $(PLANE) db env $(PORT_ARGS) < .env > .env.next; install -m 600 .env.next .env; rm -f .env.next; \
	 echo "==> redeploying $$(cat .deploy/current) with the new database addresses"; \
	 if ! $(REDEPLOY); then cp -p ".env.before-db-move-$$stamp" .env; \
	   echo "the switch failed: .env is restored, the plane still uses the old server, and the new one keeps following it"; exit 1; fi; \
	 $(PLANE) db rebind $(PORT_ARGS); \
	 $(PLANE) db finish $(DB_ARGS); \
	 echo "==> done. The old databases are untouched; the way back is .env.before-db-move-$$stamp. Put the new host in deploy/topology.yml."
move-db-abort: ## give up a move before switching: remove the replication and the copies on the new server
	@$(MOVE_LOAD); $(PLANE) db stop --drop-target $(DB_ARGS)
move-storage-check: ## can the files move? (both S3 servers answer; the buckets to copy)
	@$(MOVE_LOAD); $(PLANE) storage check
move-storage-sync: ## copy what the new S3 server lacks; run it as often as you like  [BUCKETS=a,b] [ARGS=--dry-run]
	@$(MOVE_LOAD); $(PLANE) storage sync $(if $(BUCKETS),--buckets $(BUCKETS)) $(ARGS)
move-storage-verify: ## objects and bytes on both servers, per bucket
	@$(MOVE_LOAD); $(PLANE) storage verify $(if $(BUCKETS),--buckets $(BUCKETS))
move-storage-switch: ## point the plane at the new S3 server, without stopping it
	@set -euo pipefail; $(MOVE_LOAD); $(ENV_GET); \
	 if [ -z "$${PLANE_FROM_S3_ENDPOINT:-}" ]; then \
	   export PLANE_FROM_S3_ENDPOINT="$$(get PAWABASE_STORAGE_ENDPOINT)" PLANE_FROM_S3_ACCESS_KEY="$$(get PAWABASE_STORAGE_ACCESS_KEY)" \
	          PLANE_FROM_S3_SECRET_KEY="$$(get PAWABASE_STORAGE_SECRET_KEY)" PLANE_FROM_S3_REGION="$$(get PAWABASE_STORAGE_REGION)" \
	          PLANE_FROM_S3_PATH_STYLE="$$(get PAWABASE_STORAGE_PATH_STYLE)"; fi; \
	 $(PLANE) storage sync; \
	 stamp=$$(date -u +%Y%m%d%H%M%S); cp -p .env ".env.before-storage-move-$$stamp"; \
	 $(PLANE) storage env < .env > .env.next; install -m 600 .env.next .env; rm -f .env.next; \
	 echo "==> redeploying $$(cat .deploy/current) with the new storage"; \
	 if ! $(REDEPLOY); then cp -p ".env.before-storage-move-$$stamp" .env; \
	   echo "the switch failed: .env is restored and the plane still uses the old storage"; exit 1; fi; \
	 echo "==> copying what was uploaded to the old server during the switch"; \
	 $(PLANE) storage sync; $(PLANE) storage verify || true; \
	 echo "==> done. The old storage is untouched; the way back is .env.before-storage-move-$$stamp. Put the new endpoint in deploy/topology.yml."
project-db-where: ## where a project's data lives: make project-db-where PROJECT=shop
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project where $(PROJECT)
project-db-start: ## start moving a project to its own database on the new server (PROJECT=…); it keeps serving
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project start $(PROJECT)
project-db-status: ## how far a project's move has got (PROJECT=…)
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project status $(PROJECT)
project-db-verify: ## a project's row counts on both servers (PROJECT=…)
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project verify $(PROJECT)
project-db-switch: ## point a project at its new database, without stopping it (PROJECT=…)
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project switch $(PROJECT)
project-db-abort: ## give up a project's move before switching (PROJECT=…)
	@$(NEED_PROJECT); $(MOVE_LOAD); $(PLANE) project stop --drop-target $(PROJECT)
project-new: ## a new project with its own database: make project-new NAME="Acme" SLUG=acme  (PLANE_TO_APP_URL in MOVE_ENV)
	@test -n "$(NAME)" || { echo 'NAME is required: make project-new NAME="Acme" [SLUG=acme]'; exit 1; }; \
	 $(MOVE_LOAD); $(PLANE) project new "$(NAME)" $(if $(SLUG),--slug $(SLUG))
