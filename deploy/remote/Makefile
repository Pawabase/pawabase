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

.PHONY: agent-key agent-keys agent-revoke agent-check agent-credentials
agent-key: ## make an API key for Pawabase Cloud (shown ONCE, copy it): make agent-key [NAME=cloud]
	@$(COMPOSE) exec -T agent python -m pawabase_server agent key create $(NAME)
agent-keys: ## list the agent's keys
	@$(COMPOSE) exec -T agent python -m pawabase_server agent key list
agent-revoke: ## revoke a key: make agent-revoke REF=<id>
	@test -n "$(REF)" || { echo "REF is required (see make agent-keys)"; exit 1; }
	@$(COMPOSE) exec -T agent python -m pawabase_server agent key revoke $(REF)
agent-check: ## can the agent reach the database and storage?
	@$(COMPOSE) exec -T agent python -m pawabase_server agent check
agent-credentials: ## the Studio secret to give Pawabase Cloud (printed here once, on request)
	@grep '^PAWABASE_STUDIO_API_SECRET=' .env | sed 's/^PAWABASE_STUDIO_API_SECRET=/studio_secret: /'

.PHONY: restart-agent
restart-agent: ## restart the agent
	@$(COMPOSE) restart agent
