FROM python:3.12-alpine
ARG FAKE_HEALTH=ok
ARG FAKE_VERSION=dev
ARG DESTRUCTIVE=false
ENV FAKE_HEALTH=$FAKE_HEALTH FAKE_VERSION=$FAKE_VERSION PYTHONPATH=/app PYTHONUNBUFFERED=1
LABEL org.pawabase.destructive-migration=$DESTRUCTIVE
WORKDIR /app
COPY pawabase_server /app/pawabase_server
EXPOSE 8080 8090
HEALTHCHECK --interval=2s --timeout=2s --start-period=1s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"
ENTRYPOINT ["python", "-m", "pawabase_server"]
CMD ["serve"]
