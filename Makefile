COMPOSE = docker compose --env-file .env $(if $(wildcard .env.services),--env-file .env.services) --profile objects
SERVICES = kessi tablo pingr binx hustl nesto tendo

.PHONY: env up down keys test logs ps

env: ## make a .env with fresh secrets (never overwrites)
	@test -f .env || python3 -c "import secrets;k=[l.split('=')[0] for l in open('.env.example') if '=' in l];d={'PUBLIC_URL':'http://localhost','PROJECT_REF':'local'};open('.env','w').write(''.join(f'{x}={d.get(x) or secrets.token_urlsafe(24)}\n' for x in k))"

up: env ## start the instance
	$(COMPOSE) up -d --build

down: ## stop it (data stays in the volumes)
	$(COMPOSE) down

keys: ## each service's own secret key and a publishable key, from kessi
	python3 deploy/bootstrap.py

test: ## every package's and service's own tests
	cd packages/vetto && uv run --with pytest pytest -q
	@for s in $(SERVICES); do echo "== $$s"; (cd services/$$s && uv run pytest -q) || exit 1; done

logs:
	$(COMPOSE) logs -f --tail 50

ps:
	$(COMPOSE) ps
