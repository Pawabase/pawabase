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
