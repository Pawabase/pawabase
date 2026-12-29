# pawabase/core: Pawabase, one program, against your own Postgres. docker build -t pawabase/core .
# Dockerfile.all puts Postgres around it.
FROM node:22-bookworm-slim AS web
WORKDIR /studio
COPY studio/package.json studio/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY studio ./
RUN npm run build
# functions are bundled with this when they are deployed
RUN --mount=type=cache,target=/root/.npm mkdir /esbuild && cd /esbuild && npm init -y >/dev/null && npm install --no-audit --no-fund esbuild@0.25.10 && cp node_modules/@esbuild/linux-*/bin/esbuild /usr/local/bin/esbuild

FROM rust:1-bookworm AS build
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends clang cmake protobuf-compiler >/dev/null
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates ./crates
COPY src ./src
COPY examples ./examples
COPY runners/javascript/runner.wasm ./runners/javascript/runner.wasm
ARG JOBS=6
# Cargo goes by the time of a file. One changed while an earlier image was being built would seem old.
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/usr/local/cargo/git --mount=type=cache,target=/src/target \
    find src crates examples -name '*.rs' -exec touch {} + && \
    cargo build --release --locked -j $JOBS -p pawabase && cp target/release/pawabase /pawabase && /pawabase version

FROM debian:bookworm-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --home /data pawabase && install -d -o pawabase -g pawabase /data
COPY --from=web /usr/local/bin/esbuild /usr/local/bin/esbuild
COPY --from=build /src/runners/javascript/runner.wasm /app/runner.wasm
COPY --from=web /studio/dist/client /app/studio
COPY --from=build /pawabase /usr/local/bin/pawabase
ENV DATA=/data STUDIO=/app/studio FUNCTIONS_RUNNER=/app/runner.wasm ESBUILD=/usr/local/bin/esbuild
USER pawabase
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --start-period=60s --start-interval=1s CMD ["pawabase", "health"]
ENTRYPOINT ["pawabase"]
