<p align="center"><img src="badges/banner.png" alt="Pawabase: your entire application stack, ready to ship" width="100%"></p>

<p align="center"><a href="https://nobus.io"><img src="badges/host-on-nobus.png" alt="Host Pawabase on Nobus" height="44"></a></p>

# Pawabase

**Your entire application stack, ready to ship.**

Every new app starts with the same two months: sign-in, a database, an API, file uploads, live updates, and the job that has to run at midnight. Nobody ever downloaded an app for any of that.

Pawabase gives you all of it on day one. It's an open-source backend as a service that you can run anywhere, with a dashboard your whole team can use.

**Skip the plumbing. Build the part people came for.**

## What you get

- 🔑 **Sign-in, sorted.** Passwords, passkeys, magic links, Google and GitHub, teams and roles.
- 🗂️ **A database with an API already on it.** Make a table, and your app can use it straight away.
- 🛡️ **Rules in one place.** Say who can see and change what, once, and it holds everywhere.
- ⚡ **Functions.** Write a little code and run it when someone calls, when something happens, or every Monday at nine.
- 📡 **Realtime.** Chat, live orders, who's online. Everyone sees it the moment it happens.
- 🖼️ **Files.** Upload, share and resize pictures, on your own disk or in S3.
- 💌 **Email and webhooks.** Send the receipt, hear about the payment, and try again when something is down.
- 🎛️ **Studio.** One friendly dashboard for your data, your users and everything that happened today.

## Small server? No problem

Pawabase is one program and a Postgres database. That's the whole list. It starts in seconds and is happy on a 512 MB server, so your side project doesn't need a big project's bill.

And because it's plain Postgres underneath, your data is always yours to take.

## Try it

You only need Docker.

```sh
git clone https://github.com/Pawabase/pawabase && cd pawabase
./setup.sh
IMAGE=pawabase/pawabase:2.0.0 docker compose up -d
```

Open <http://localhost:8000> and sign in with the `ADMIN_PASSWORD` that `setup.sh` put in `.env`. That's your backend. Go and build something.

Putting it on a real server? [Settings](docs/SETTINGS.md) covers HTTPS, file storage and email.

> **Coming from 1.x?** Version 2 is a new program, and there's no way to move a 1.x project to it yet. Stay on your current version for now.

## Don't want to run it yourself?

[Pawabase Cloud](https://pawabase.com) hosts Pawabase for you. Prefer your own server? We like [Nobus](https://nobus.io), a cloud in Lagos.

## Who's behind this

A handful of developers with very little money and a lot of care. If Pawabase saves you a weekend, give it a star, tell a friend, or send us an idea. It matters more than you'd think.

## Join in

- Found a bug or missing something? [Open an issue](https://github.com/Pawabase/pawabase/issues/new/choose).
- Found a security problem? Please [tell us privately](SECURITY.md).
- Want to work on the code? Start with [how it's built](docs/ARCHITECTURE.md) and [where things go](docs/BUILDING.md). Every address is in the [API list](docs/API.md).
- Writing Rust? The pieces underneath are packages of their own: meet [AX1S](crates/ax1s/README.md).

Everyone is welcome, and we ask everyone to be [kind](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE).
