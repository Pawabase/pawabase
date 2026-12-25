# Built from the repository root: docker build -f apps/mail/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/apps/mail
COPY apps/mail/pyproject.toml apps/mail/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/mail/mail ./mail
# (the image already has a user called mail)
RUN useradd --system --uid 10001 pawamail
USER pawamail
EXPOSE 33917
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:33917/healthz').status==200 else 1)"
CMD ["/srv/apps/mail/.venv/bin/uvicorn", "mail.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "33917", "--timeout-keep-alive", "65", "--no-access-log", "--proxy-headers"]
