// Build every image with buildx: `docker buildx bake -f docker/bake.hcl` (add `--push` to publish, `--set *.platform=linux/amd64,linux/arm64` for both).
variable "REGISTRY" { default = "pawabase" }
variable "TAG"      { default = "dev" }

group "default" { targets = ["idhub", "tablo", "storage_api", "realtime", "flowrun", "control", "logs", "gateway", "studio"] }

target "_base" {
  context = "."
  args    = { VERSION = TAG }
  labels  = {
    "org.opencontainers.image.source"  = "https://github.com/Pawabase/pawabase-instance"
    "org.opencontainers.image.licenses" = "MIT"
    "org.opencontainers.image.version" = TAG
  }
}

target "idhub" {
  inherits   = ["_base"]
  dockerfile = "apps/idhub/Dockerfile"
  tags       = ["${REGISTRY}/idhub:${TAG}"]
}

target "tablo" {
  inherits   = ["_base"]
  dockerfile = "apps/tablo/Dockerfile"
  tags       = ["${REGISTRY}/tablo:${TAG}"]
}

target "storage_api" {
  inherits   = ["_base"]
  dockerfile = "apps/storage_api/Dockerfile"
  tags       = ["${REGISTRY}/storage_api:${TAG}"]
}

target "realtime" {
  inherits   = ["_base"]
  dockerfile = "apps/realtime/Dockerfile"
  tags       = ["${REGISTRY}/realtime:${TAG}"]
}

target "flowrun" {
  inherits   = ["_base"]
  dockerfile = "apps/flowrun/Dockerfile"
  tags       = ["${REGISTRY}/flowrun:${TAG}"]
}

target "control" {
  inherits   = ["_base"]
  dockerfile = "apps/control/Dockerfile"
  tags       = ["${REGISTRY}/control:${TAG}"]
}

target "logs" {
  inherits   = ["_base"]
  dockerfile = "apps/logs/Dockerfile"
  tags       = ["${REGISTRY}/logs:${TAG}"]
}

target "gateway" {
  inherits   = ["_base"]
  dockerfile = "apps/gateway/Dockerfile"
  tags       = ["${REGISTRY}/gateway:${TAG}"]
}

target "studio" {
  inherits   = ["_base"]
  dockerfile = "apps/studio/Dockerfile"
  tags       = ["${REGISTRY}/studio:${TAG}"]
}
