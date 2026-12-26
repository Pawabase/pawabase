// Build every image with buildx: `docker buildx bake -f docker/bake.hcl` (add `--push` to publish, `--set *.platform=linux/amd64,linux/arm64` for both).
variable "REGISTRY" { default = "pawabase" }
variable "TAG"      { default = "dev" }
// Added to the image tag only: the release builds each architecture under its own tag (v1.2.0-arm64) and then joins them under v1.2.0.
variable "SUFFIX"   { default = "" }

// The all-in-one image is built FROM the published part images; these name which release of each it holds (docker/aio/release.json "parts").
variable "IDHUB_VERSION"       { default = "latest" }
variable "TABLO_VERSION"       { default = "latest" }
variable "STORAGE_API_VERSION" { default = "latest" }
variable "REALTIME_VERSION"    { default = "latest" }
variable "MAIL_VERSION"        { default = "latest" }
variable "FUNCTIONS_VERSION"   { default = "latest" }
variable "CONTROL_VERSION"     { default = "latest" }
variable "LOGS_VERSION"        { default = "latest" }
variable "GATEWAY_VERSION"     { default = "latest" }
variable "STUDIO_VERSION"      { default = "latest" }

group "default" { targets = ["idhub", "tablo", "storage_api", "realtime", "mail", "functions", "control", "logs", "gateway", "studio", "recovery"] }

target "_base" {
  context = "."
  args    = { VERSION = TAG }
  labels  = {
    "org.opencontainers.image.source"  = "https://github.com/Pawabase/pawabase"
    "org.opencontainers.image.licenses" = "MIT"
    "org.opencontainers.image.version" = TAG
  }
}

target "idhub" {
  inherits   = ["_base"]
  dockerfile = "apps/idhub/Dockerfile"
  tags       = ["${REGISTRY}/idhub:${TAG}${SUFFIX}"]
}

target "tablo" {
  inherits   = ["_base"]
  dockerfile = "apps/tablo/Dockerfile"
  tags       = ["${REGISTRY}/tablo:${TAG}${SUFFIX}"]
}

target "storage_api" {
  inherits   = ["_base"]
  dockerfile = "apps/storage_api/Dockerfile"
  tags       = ["${REGISTRY}/storage_api:${TAG}${SUFFIX}"]
}

target "realtime" {
  inherits   = ["_base"]
  dockerfile = "apps/realtime/Dockerfile"
  tags       = ["${REGISTRY}/realtime:${TAG}${SUFFIX}"]
}

target "mail" {
  inherits   = ["_base"]
  dockerfile = "apps/mail/Dockerfile"
  tags       = ["${REGISTRY}/mail:${TAG}${SUFFIX}"]
}

target "functions" {
  inherits   = ["_base"]
  dockerfile = "apps/functions/Dockerfile"
  tags       = ["${REGISTRY}/functions:${TAG}${SUFFIX}"]
}

target "control" {
  inherits   = ["_base"]
  dockerfile = "apps/control/Dockerfile"
  tags       = ["${REGISTRY}/control:${TAG}${SUFFIX}"]
}

target "logs" {
  inherits   = ["_base"]
  dockerfile = "apps/logs/Dockerfile"
  tags       = ["${REGISTRY}/logs:${TAG}${SUFFIX}"]
}

target "gateway" {
  inherits   = ["_base"]
  dockerfile = "apps/gateway/Dockerfile"
  tags       = ["${REGISTRY}/gateway:${TAG}${SUFFIX}"]
}

target "studio" {
  inherits   = ["_base"]
  dockerfile = "apps/studio/Dockerfile"
  tags       = ["${REGISTRY}/studio:${TAG}${SUFFIX}"]
}

// Keeps the history of a project's database (docker/vm/recovery.sh). Only projects that ask for it run it.
target "recovery" {
  inherits   = ["_base"]
  dockerfile = "apps/recovery/Dockerfile"
  tags       = ["${REGISTRY}/recovery:${TAG}${SUFFIX}"]
}

// Not in the default group: it is released on its own (tag pawabase-vX.Y.Z), after the parts it holds.
target "pawabase" {
  inherits   = ["_base"]
  dockerfile = "docker/aio/Dockerfile"
  tags       = ["${REGISTRY}/pawabase:${TAG}${SUFFIX}"]
  args = {
    VERSION = TAG, REGISTRY = REGISTRY,
    IDHUB_VERSION = IDHUB_VERSION, TABLO_VERSION = TABLO_VERSION, STORAGE_API_VERSION = STORAGE_API_VERSION, REALTIME_VERSION = REALTIME_VERSION,
    MAIL_VERSION = MAIL_VERSION, FUNCTIONS_VERSION = FUNCTIONS_VERSION, CONTROL_VERSION = CONTROL_VERSION, LOGS_VERSION = LOGS_VERSION, GATEWAY_VERSION = GATEWAY_VERSION, STUDIO_VERSION = STUDIO_VERSION,
  }
}
