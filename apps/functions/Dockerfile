# Built from the repository root: docker build -f apps/functions/Dockerfile .
# The runner: one sandboxed program that runs every function's code.
FROM --platform=$BUILDPLATFORM node:22-slim AS runner
WORKDIR /runner
COPY apps/functions/runner/package.json apps/functions/runner/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/functions/runner ./
RUN npm run build

# The program that puts a function's code and packages together
FROM node:22-slim AS esbuild
RUN npm install --no-audit --no-fund --prefix /esbuild esbuild@0.25.8 && cp "$(find /esbuild/node_modules/@esbuild -name esbuild -type f | head -1)" /usr/local/bin/esbuild

# Spin has its own name for each processor. Only the one being built for is fetched
FROM scratch AS spin-amd64
ADD https://github.com/spinframework/spin/releases/download/v4.4.0/spin-v4.4.0-static-linux-amd64.tar.gz /spin.tgz
FROM scratch AS spin-arm64
ADD https://github.com/spinframework/spin/releases/download/v4.4.0/spin-v4.4.0-static-linux-aarch64.tar.gz /spin.tgz
FROM spin-${TARGETARCH} AS spin

# What it takes to make the parts below stays here: only the results go into the image
FROM python:3.12-slim AS made
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
COPY --from=spin /spin.tgz /tmp/spin.tgz
RUN tar xzf /tmp/spin.tgz -C /usr/local/bin spin
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/apps/functions
COPY apps/functions/pyproject.toml apps/functions/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /srv/apps/functions
COPY --from=made /usr/local/bin/spin /usr/local/bin/spin
COPY --from=esbuild /usr/local/bin/esbuild /usr/local/bin/esbuild
COPY --from=made /srv/apps/functions /srv/apps/functions
COPY --from=runner /runner/dist/runner.wasm /srv/runner.wasm
RUN useradd --create-home --uid 10001 functions && mkdir /data && chown functions /data
USER functions
COPY apps/functions/functions ./functions
# Compiling the runner takes half a minute and more memory than a small server has: done here, and found again when Spin starts
RUN /srv/apps/functions/.venv/bin/python -m functions.warm
VOLUME /data
EXPOSE 37619
HEALTHCHECK --interval=10s --timeout=3s --retries=5 --start-period=60s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:37619/healthz').status==200 else 1)"
CMD ["/srv/apps/functions/.venv/bin/uvicorn", "functions.app:app", "--factory", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--port", "37619", "--timeout-keep-alive", "65", "--no-access-log", "--proxy-headers"]
