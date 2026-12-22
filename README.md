<p align="center"><a href="https://nobus.io"><img src="badges/dist/host-on-nobus.png" alt="Host Pawabase on Nobus" height="44"></a></p>

<p align="center"><img src="badges/dist/banner.png" alt="Pawabase" width="100%"></p>

# Pawabase

**Your whole backend, in one place.**

Every app we've built started the same way: two months of sign-in, a database with an API on top, file uploads, live updates, jobs that
run at night, and some way to find out what broke. None of it was the app, and all of it had to exist first.

So we built it once, properly, and put it here for anyone to use. Pawabase is the backend of a project, ready on the first day, with a
dashboard called Studio where you and the people you work with can see and change all of it.

## What's in the box

- **Sign-in and accounts.** Sign-up, sessions, API keys and the rules for who can do what.
- **Your data, with an API.** Make a table in Studio and it's available to your app straight away.
- **Files.** Upload, store and share them, on your own disk or any S3-compatible store.
- **Realtime.** Push changes to everyone who's looking, the moment they happen.
- **Automations.** Send the email, run the nightly job, call the webhook.
- **Logs.** Every request and every error in one place you can search.
- **Studio.** One dashboard for all of the above.

It all runs on plain Postgres, so your data is never stuck here.

## Quick start

You only need Docker.

```bash
git clone https://github.com/Pawabase/pawabase && cd pawabase
bin/pawabase up
```

Give it a minute, then open Studio at <http://localhost:43519>. `bin/pawabase studio` tells you how to sign in.

## Pawabase Cloud

Would rather not run it yourself? [Pawabase Cloud](https://pawabase.com) is this same project, hosted for you, with backups and updates
taken care of. If you'd rather run it on your own server, we like [Nobus](https://nobus.io), a cloud in Lagos. It works well there.

## Who's behind this

A handful of developers with very little money and a lot of care. There's no company behind Pawabase with a marketing team, so if it
helps you, tell someone, star it, or send us a bug or an idea. It matters more than you'd think.

## Contributing

- Found a bug, or want something it doesn't do yet? [Open an issue](https://github.com/Pawabase/pawabase/issues/new/choose).
- Want to help build it? [CONTRIBUTING.md](CONTRIBUTING.md) is the place to start.
- Found a security problem? Please tell us privately: [SECURITY.md](SECURITY.md).

Everyone is welcome here, and we ask everyone to be kind: [code of conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE).

<sub>Running it for real? `bin/pawabase help` lists every command, and [docker/README.md](docker/README.md) covers production, backups and monitoring. Working on the code with an AI agent? Start at [AGENTS.md](AGENTS.md).</sub>
