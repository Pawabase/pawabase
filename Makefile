COMPOSE = docker compose --profile objects
SERVICES = idhub tablo realtime storage_api flowrun control ai

.PHONY: env up down test logs ps

env: ## make a .env with fresh secrets and keys (never overwrites); needs only Docker
	@test -f .env || docker run --rm -v "$$PWD":/w -w /w python:3.12-slim sh -c "pip install -q --disable-pip-version-check cryptography && python deploy/setup.py"

up: env ## build and start the instance
	$(COMPOSE) up -d --build --wait

down: ## stop it (data stays in the volumes)
	$(COMPOSE) down

test: ## every package's and service's own tests
	cd packages/vetto && uv run --with pytest pytest -q
	@for s in $(SERVICES); do echo "== $$s"; (cd services/$$s && uv run pytest -q) || exit 1; done

logs:
	$(COMPOSE) logs -f --tail 50

ps:
	$(COMPOSE) ps
