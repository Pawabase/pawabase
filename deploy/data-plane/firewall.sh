#!/bin/sh
# DOCKER-USER runs before Docker's own forwarding rules, so these apply to published ports.
# Allowed sources: the addresses in allowed-sources.txt (this cell's API server) and this host. Everyone else is dropped on the data ports.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
[ -f "$DIR/.env" ] && . "$DIR/.env"
PORTS="${DATA_PLANE_POSTGRES_PORT:-5432},${DATA_PLANE_PGBOUNCER_PORT:-6432},${DATA_PLANE_S3_PORT:-9000},${DATA_PLANE_REDIS_PORT:-6379}"
IFACE=$(ip route get 1.1.1.1 | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
CHAIN=PAWABASE-DATA
iptables -N $CHAIN 2>/dev/null || iptables -F $CHAIN
iptables -D DOCKER-USER -j $CHAIN 2>/dev/null || true
for source in $(grep -v '^#' "$DIR/allowed-sources.txt"); do
  iptables -A $CHAIN -s "$source" -j RETURN
done
iptables -A $CHAIN -s 127.0.0.0/8 -j RETURN
iptables -A $CHAIN -s 172.16.0.0/12 -j RETURN
iptables -A $CHAIN -i "$IFACE" -p tcp -m multiport --dports "$PORTS" -j DROP
iptables -A $CHAIN -j RETURN
iptables -I DOCKER-USER 1 -j $CHAIN
