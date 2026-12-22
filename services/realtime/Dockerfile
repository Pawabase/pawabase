# Built from the repository root: docker build -f services/realtime/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
# gatekit is installed from their own packages, not imported from a sibling folder
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/realtime
COPY services/realtime/pyproject.toml services/realtime/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/realtime/realtime ./realtime
RUN useradd --system --uid 10001 realtime
USER realtime
EXPOSE 41827
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:41827/healthz').status==200 else 1)"
CMD ["/srv/services/realtime/.venv/bin/uvicorn", "realtime.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "41827", "--timeout-keep-alive", "65", "--ws-ping-interval", "30", "--ws-ping-timeout", "90", "--ws-max-size", "1048576", "--proxy-headers", "--no-access-log"]
