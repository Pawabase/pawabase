# mail — Pawabase

Sends your project's email: templates, scheduled sending, retries, and what became of every message. Optional: the other services run without it, and sign-in email does not go through it.

Part of [Pawabase](https://github.com/Pawabase/pawabase), a developer platform for building complete systems: data and APIs, sign-in, files, realtime, functions and Studio, on your own Postgres. This image is one service of a Pawabase instance; it is not meant to be run alone.

## Run it

The whole instance starts from the repository's compose file:

```sh
git clone https://github.com/Pawabase/pawabase && cd pawabase
bin/pawabase setup
bin/pawabase up
```

Compose picks the version of this image from `MAIL_VERSION` (default `latest`). On Pawabase Cloud, updates are applied for you, one service at a time, without stopping traffic.

## Tags

- `X.Y.Z`: a release of this service. Each Pawabase service is versioned and released on its own (tag `mail-vX.Y.Z`).
- `latest`: the newest stable release (pre-releases are never `latest`).
- Images are multi-arch: `linux/amd64` and `linux/arm64`.

## Port

`33917` inside the container.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=mail-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
- Security: https://github.com/Pawabase/pawabase/blob/main/SECURITY.md

Licensed as in the repository.
