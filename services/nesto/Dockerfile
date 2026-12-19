# Built from the repository root: docker build -f services/nesto/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
# vetto is installed from its own package, not imported from a sibling folder
COPY packages/vetto /srv/packages/vetto
COPY packages/gatekit /srv/packages/gatekit
COPY packages/rows /srv/packages/rows
WORKDIR /srv/services/nesto
COPY services/nesto/pyproject.toml services/nesto/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/nesto/nesto ./nesto
RUN useradd --system --uid 10001 nesto && mkdir -p storage && chown nesto storage
USER nesto
EXPOSE 31748
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:31748/healthz').status==200 else 1)"
CMD ["/srv/services/nesto/.venv/bin/uvicorn", "nesto.app:app", "--host", "0.0.0.0", "--port", "31748", "--proxy-headers"]
