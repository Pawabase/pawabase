#!/bin/sh
set -e
ssh-keygen -A >/dev/null
echo "deploy:${DEPLOY_PASSWORD:-unused-$$}" | chpasswd
if [ -f /authorized_keys ]; then cp /authorized_keys /home/deploy/.ssh/authorized_keys; chown deploy: /home/deploy/.ssh/authorized_keys; chmod 600 /home/deploy/.ssh/authorized_keys; fi
# let the deploy user use the host's Docker socket whatever group owns it
if [ -S /var/run/docker.sock ]; then
  gid=$(stat -c %g /var/run/docker.sock)
  getent group "$gid" >/dev/null || addgroup -g "$gid" dockersock
  addgroup deploy "$(getent group "$gid" | cut -d: -f1)" 2>/dev/null || true
fi
exec /usr/sbin/sshd -D -e
