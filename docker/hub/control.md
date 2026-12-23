# control — Pawabase

The dashboard's door. It holds what the other services leave behind: requests, mail, secrets, docs, and the shape of an environment as a whole.

Part of [Pawabase](https://github.com/Pawabase/pawabase), a developer platform for building complete systems: data and APIs, sign-in, files, realtime, flows and Studio, on your own Postgres. This image is one service of a Pawabase instance; it is not meant to be run alone.

## Run it

The whole instance starts from the repository's compose file:

```sh
git clone https://github.com/Pawabase/pawabase && cd pawabase
bin/pawabase setup
bin/pawabase up
```

Compose picks the version of this image from `CONTROL_VERSION` (default `latest`). On Pawabase Cloud, updates are applied for you, one service at a time, without stopping traffic.

## Tags

- `X.Y.Z`: a release of this service. Each Pawabase service is versioned and released on its own (tag `control-vX.Y.Z`).
- `latest`: the newest stable release (pre-releases are never `latest`).
- Images are multi-arch: `linux/amd64` and `linux/arm64`.

## Port

`31748` inside the container.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=control-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
- Security: https://github.com/Pawabase/pawabase/blob/main/SECURITY.md

Licensed as in the repository.
