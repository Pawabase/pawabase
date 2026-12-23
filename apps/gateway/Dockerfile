# The instance's gateway: one container that takes every request (HTTP on 80, HTTPS on 443), checks the signed API key, and sends the request to the
# service that answers it. Built from the repository root: docker build -f apps/gateway/Dockerfile .
FROM traefik:v3.1
WORKDIR /
COPY apps/gateway/plugins-local /plugins-local
COPY apps/gateway/routes.yml.tmpl /gateway/routes.yml.tmpl
COPY apps/gateway/entrypoint.sh /gateway/entrypoint.sh
EXPOSE 80 443
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD wget -q --spider http://127.0.0.1:8082/ping || exit 1
ENTRYPOINT ["/gateway/entrypoint.sh"]
CMD ["--providers.file.directory=/etc/traefik/dynamic", "--providers.file.watch=true", \
     "--providers.http.endpoint=http://flowrun:46093/internal/v1/gateway-routes", "--providers.http.pollInterval=3s", "--providers.http.pollTimeout=3s", \
     "--experimental.localPlugins.pawabase_gateway.moduleName=github.com/pawabase/pawabase_gateway", \
     "--entrypoints.web.address=:80", "--entrypoints.websecure.address=:443", \
     "--entrypoints.web.http.middlewares=retry@file", "--entrypoints.websecure.http.middlewares=retry@file", "--entrypoints.websecure.http.tls=true", \
     "--entrypoints.web.forwardedHeaders.insecure=true", "--entrypoints.websecure.forwardedHeaders.insecure=true", \
     "--entrypoints.web.transport.respondingTimeouts.readTimeout=0s", "--entrypoints.websecure.transport.respondingTimeouts.readTimeout=0s", \
     "--entrypoints.web.transport.respondingTimeouts.idleTimeout=600s", "--entrypoints.websecure.transport.respondingTimeouts.idleTimeout=600s", \
     "--entrypoints.ping.address=:8082", "--ping.entryPoint=ping", \
     "--serversTransport.forwardingTimeouts.idleConnTimeout=30s", \
     "--accesslog=true", "--accesslog.format=json", "--accesslog.filepath=/front-logs/access.log", \
     "--accesslog.fields.defaultmode=keep", "--accesslog.fields.headers.defaultmode=drop", \
     "--accesslog.fields.headers.names.User-Agent=keep", "--accesslog.fields.headers.names.X-Forwarded-For=keep", \
     "--accesslog.fields.headers.names.Cf-Ipcountry=keep", "--accesslog.fields.headers.names.X-Pb-Role=keep", \
     "--accesslog.fields.headers.names.X-Pb-Key=keep", "--accesslog.fields.headers.names.X-Request-Id=keep", \
     "--log.level=INFO"]
