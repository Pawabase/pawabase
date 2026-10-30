# MinIO withdrew its public images; build the final community release and its client from source.
FROM golang:1.25-alpine AS build
ARG MINIO_VERSION=RELEASE.2025-10-15T17-29-55Z
RUN apk add --no-cache git
WORKDIR /src
RUN git clone --depth 1 --branch "${MINIO_VERSION}" https://github.com/minio/minio.git . \
    && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/minio .
RUN CGO_ENABLED=0 GOBIN=/out go install -trimpath -ldflags="-s -w" github.com/minio/mc@latest

FROM alpine:3.21
RUN apk add --no-cache ca-certificates
COPY --from=build /out/minio /usr/local/bin/minio
COPY --from=build /out/mc /usr/local/bin/mc
VOLUME ["/data"]
ENTRYPOINT ["minio"]
