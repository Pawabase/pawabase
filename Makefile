# Thin wrapper over bin/pawabase (run `bin/pawabase help` for everything it can do).
# Pick compose variants with PAWABASE_STACKS, e.g. `make up PAWABASE_STACKS=prod,backup`.
PB = bin/pawabase
SERVICES = idhub tablo realtime storage_api flowrun mail functions control logs

.DEFAULT_GOAL := help
.PHONY: help env up down restart status logs psql doctor backup test test-sqlite studio clean

help: ## list the targets
	@grep -E '^[a-z_]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

env: ## write .env with fresh secrets and keys (never overwrites)
	@$(PB) setup

up: ## build and start the instance, with Studio
	@$(PB) up

down: ## stop it (data stays in the volumes)
	@$(PB) down

restart: ## restart it
	@$(PB) restart

status: ## what is running
	@$(PB) status

logs: ## follow the logs
	@$(PB) logs

psql: ## a SQL prompt on the database
	@$(PB) psql

doctor: ## check Docker, .env, ports and health
	@$(PB) doctor

backup: ## dump the database and files into ./backups
	@$(PB) backup

studio: ## where Studio is and how to sign in
	@$(PB) studio

test-sqlite: ## the services' tests with their tables in SQLite files (no database server needed)
	@for s in idhub tablo storage_api flowrun mail logs; do echo "== $$s"; (cd apps/$$s && PAWABASE_TEST_ENGINE=sqlite uv run pytest -q) || exit 1; done

test: ## every package's and app's own tests
	cd packages/gatekit && uv run pytest -q
	@for s in $(SERVICES) together; do echo "== $$s"; (cd apps/$$s && uv run pytest -q) || exit 1; done

clean: ## stop and delete this instance's data (asks first)
	@$(PB) clean
