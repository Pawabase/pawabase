# Built from the repository root: docker build -f services/tablo/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
# vetto is installed from its own package, not imported from a sibling folder
COPY packages/vetto /srv/packages/vetto
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/tablo
COPY services/tablo/pyproject.toml services/tablo/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/tablo/tablo ./tablo
RUN useradd --system --uid 10001 tablo
USER tablo
EXPOSE 29653
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:29653/healthz').status==200 else 1)"
CMD ["/srv/services/tablo/.venv/bin/uvicorn", "tablo.app:app", "--host", "0.0.0.0", "--port", "29653", "--proxy-headers"]
