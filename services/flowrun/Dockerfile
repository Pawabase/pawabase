# Built from the repository root: docker build -f services/flowrun/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/flowrun
COPY services/flowrun/pyproject.toml services/flowrun/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/flowrun/flowrun ./flowrun
RUN useradd --system --uid 10001 flowrun
USER flowrun
EXPOSE 46093
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:46093/healthz').status==200 else 1)"
CMD ["/srv/services/flowrun/.venv/bin/uvicorn", "flowrun.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "46093", "--timeout-keep-alive", "65", "--proxy-headers"]
