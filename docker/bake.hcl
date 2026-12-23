// Build every image with buildx: `docker buildx bake -f docker/bake.hcl` (add `--push` to publish, `--set *.platform=linux/amd64,linux/arm64` for both).
variable "REGISTRY" { default = "pawabase" }
variable "TAG"      { default = "dev" }
// Added to the image tag only: the release builds each architecture under its own tag (v1.2.0-arm64) and then joins them under v1.2.0.
variable "SUFFIX"   { default = "" }

group "default" { targets = ["idhub", "tablo", "storage_api", "realtime", "flowrun", "control", "logs", "gateway", "studio"] }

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

target "flowrun" {
  inherits   = ["_base"]
  dockerfile = "apps/flowrun/Dockerfile"
  tags       = ["${REGISTRY}/flowrun:${TAG}${SUFFIX}"]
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
