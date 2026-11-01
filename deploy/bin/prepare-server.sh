#!/usr/bin/env bash
# Make a fresh Ubuntu server ready: Docker, the few packages the deploy needs, and the directory the deploy writes into. Safe to run again.
#   prepare-server.sh <user@host> <port> <dir>...     (runs the setup over SSH as that user, who needs sudo; SSH_JUMP=user@host:port goes through that server first)
set -Eeuo pipefail
TARGET=${1:?usage: prepare-server.sh <user@host> <port> <dir>...}; PORT=${2:?port}; shift 2
SSH=(ssh -p "$PORT" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 ${SSH_JUMP:+-J "$SSH_JUMP"})
echo "==> preparing $TARGET (Docker, packages, directories)"
"${SSH[@]}" "$TARGET" bash -s -- "$@" <<'REMOTE'
set -Eeuo pipefail
SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo -n"
$SUDO true 2>/dev/null || { echo "this user needs passwordless sudo (Ubuntu cloud images have it for the default user)" >&2; exit 1; }
need=""; for p in curl iptables rsync git; do command -v "$p" >/dev/null 2>&1 || need="$need $p"; done
if [ -n "$need" ]; then $SUDO apt-get update -qq && DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y -qq $need >/dev/null; fi
if ! command -v docker >/dev/null 2>&1; then curl -fsSL https://get.docker.com | $SUDO sh >/dev/null 2>&1; fi
$SUDO systemctl enable --now docker >/dev/null 2>&1 || true
# On many cloud networks the packet size (MTU) is below 1500, and Docker's bridge still uses 1500: small requests work, big downloads stall (apt, pip, images).
# Make Docker's bridge no larger than the server's network. The daemon restarts only when something has to change and nothing is running.
nic=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
hostmtu=$(cat "/sys/class/net/$nic/mtu" 2>/dev/null || echo 1500)
echo "network: $nic, MTU $hostmtu"
if [ "$hostmtu" -lt 1500 ] && ! grep -q '"mtu"' /etc/docker/daemon.json 2>/dev/null; then
  $SUDO python3 - "$hostmtu" <<'PY'
import json, os, sys
path = "/etc/docker/daemon.json"
config = json.load(open(path)) if os.path.exists(path) and os.path.getsize(path) else {}
config["mtu"] = int(sys.argv[1])
os.makedirs("/etc/docker", exist_ok=True)
json.dump(config, open(path, "w"), indent=2)
PY
  if [ -z "$(docker ps -q 2>/dev/null)" ]; then $SUDO systemctl restart docker && echo "Docker's network MTU set to $hostmtu"; else echo "Docker's MTU is set to $hostmtu in /etc/docker/daemon.json; restart Docker when nothing is running for it to apply"; fi
fi
[ "$(id -u)" = 0 ] || $SUDO usermod -aG docker "$(id -un)"
for dir in "$@"; do $SUDO install -d -o "$(id -un)" -g "$(id -gn)" "$dir"; done
docker --version
REMOTE
# a fresh login picks up the new docker group: this must work without sudo
"${SSH[@]}" "$TARGET" 'docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1' \
  || { echo "Docker is installed but this user cannot use it yet. Log out of any open SSH sessions to that server and run the command again." >&2; exit 1; }
echo "    ready"
