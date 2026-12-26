# Built from the repository root: docker build -f apps/recovery/Dockerfile .
# WAL-G and Litestream, each under its own name for the processor being built for.
FROM scratch AS tools-amd64
ADD --checksum=sha256:5dac31ca337fda10a0e22cf722ee751cd64d4b972fb99fe3cedac1f73f5a2fa4 https://github.com/wal-g/wal-g/releases/download/v3.0.10/wal-g-pg-22.04-amd64.tar.gz /wal-g.tgz
ADD --checksum=sha256:c6bf22d41d4d33a1b7bdcab72babba74f412d20b3404ac4079dd32902c914cb6 https://github.com/benbjohnson/litestream/releases/download/v0.5.21/litestream-0.5.21-linux-x86_64.tar.gz /litestream.tgz
FROM scratch AS tools-arm64
ADD --checksum=sha256:d1b720fc1f6f716939fbf29c32b755994dd96a9b374de03cdab607d036bfaea7 https://github.com/wal-g/wal-g/releases/download/v3.0.10/wal-g-pg-22.04-aarch64.tar.gz /wal-g.tgz
ADD --checksum=sha256:9633042e7586712b44412c8e4326175cb27ffd23f44696a2cea82100685be066 https://github.com/benbjohnson/litestream/releases/download/v0.5.21/litestream-0.5.21-linux-arm64.tar.gz /litestream.tgz
FROM tools-${TARGETARCH} AS tools

FROM debian:trixie-slim AS unpacked
COPY --from=tools / /tmp/
RUN tar xzf /tmp/wal-g.tgz -C /tmp && install -m 755 /tmp/wal-g-pg-* /usr/local/bin/wal-g && tar xzf /tmp/litestream.tgz -C /usr/local/bin litestream

# The project's own Postgres (compose.yml, db): the past is rebuilt with the very same one
FROM pgvector/pgvector:pg16
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends python3 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=unpacked /usr/local/bin/wal-g /usr/local/bin/litestream /usr/local/bin/
WORKDIR /srv
COPY apps/recovery/recovery ./recovery
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
VOLUME /state
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD test -e /state/status.json
ENTRYPOINT ["python3", "-m", "recovery"]
CMD ["watch"]
