# Shared by start.sh and rollout.sh (sourced). The instance is /opt/pawabase; which version of each service runs is in versions.env, one line
# per service (TABLO_VERSION=1.4.2), so updating one service changes one line and nothing else.
cd /opt/pawabase
COMPOSE="docker compose --env-file .env --env-file versions.env -f compose.yml -f docker/compose/prod.yml -f docker/compose/public.yml"
env_value() { sed -n "s/^$1=//p" .env | head -1; }
version_var() { printf '%s_VERSION' "$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"; }
installed_version() { sed -n "s/^$(version_var "$1")=//p" versions.env | head -1; }
set_version() {
  local var; var="$(version_var "$1")"
  if grep -q "^$var=" versions.env; then sed -i "s/^$var=.*/$var=$2/" versions.env; else echo "$var=$2" >> versions.env; fi
}
docker_login() {
  local user token; user="$(env_value DOCKERHUB_USER)"; token="$(env_value DOCKERHUB_TOKEN)"
  # A logged-in pull counts against our account, not against this server's shared address.
  if [ -n "$user" ] && [ -n "$token" ]; then printf '%s' "$token" | docker login --username "$user" --password-stdin >/dev/null; fi
}
. docker/vm/sizes.sh
