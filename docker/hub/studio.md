# studio — Pawabase

The Studio app (TanStack Start). One Node server draws the page, serves the built files and signs the operator's session.

Part of [Pawabase](https://github.com/Pawabase/pawabase), a developer platform for building complete systems: data and APIs, sign-in, files, realtime, functions and Studio, on your own Postgres. This image is one service of a Pawabase instance; it is not meant to be run alone.

## Run it

The whole instance starts from the repository's compose file:

```sh
git clone https://github.com/Pawabase/pawabase && cd pawabase
bin/pawabase setup
bin/pawabase up
```

Compose picks the version of this image from `STUDIO_VERSION` (default `latest`). On Pawabase Cloud, updates are applied for you, one service at a time, without stopping traffic.

## Tags

- `X.Y.Z`: a release of this service. Each Pawabase service is versioned and released on its own (tag `studio-vX.Y.Z`).
- `latest`: the newest stable release (pre-releases are never `latest`).
- Images are multi-arch: `linux/amd64` and `linux/arm64`.

## Port

`43519` inside the container.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=studio-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
- Security: https://github.com/Pawabase/pawabase/blob/main/SECURITY.md

Licensed as in the repository.
