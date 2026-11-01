# A stand-in for an API server: sshd, bash, flock and a Docker CLI that talks to the host's Docker through its socket,
# so a deploy over SSH starts real containers.
FROM alpine:3.20
RUN apk add --no-cache openssh-server bash util-linux curl coreutils diffutils tar gzip docker-cli docker-cli-compose git openssh-client \
 && adduser -D -s /bin/bash deploy && passwd -u deploy \
 && mkdir -p /opt/pawabase /opt/pawabase-data /home/deploy/.ssh && chown -R deploy: /opt/pawabase /opt/pawabase-data /home/deploy/.ssh && chmod 700 /home/deploy/.ssh
COPY sshd_config /etc/ssh/sshd_config
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
