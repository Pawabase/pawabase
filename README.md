<p align="center"><img src="badges/dist/banner.png" alt="Pawabase" width="100%"></p>

# Build the product. Skip the backend.

Every app needs the same things before it can do anything interesting: people who can sign up and sign in, a place to keep their data,
somewhere to put their files, live updates, jobs that run on their own, and a way to see what is going on. Teams spend months on this.

**Pawabase gives you all of it, working, on day one.** Describe what you are building, and you get a complete, secure backend for it, plus a
dashboard called Studio where you and your team can look after everything without needing to be backend experts.

It is open source and free to run yourself. Or let us run it for you.

## What you get

- **Accounts that just work.** Sign-up, sign-in, passwords, sessions and API keys, with the safe defaults already chosen.
- **Your data, ready to use.** Make a table and it is instantly available to your app, with rules for who can see and change what.
- **Files, handled.** Upload, store and share pictures and documents with private links and per-folder rules.
- **Live, as it happens.** Show changes to everyone the moment they are made: chats, dashboards, collaboration.
- **Automations.** Send an email when someone signs up, run a job every night, call another service when something changes.
- **Know what is happening.** Every request and every error in one place, searchable, with the health of your project at a glance.
- **One calm dashboard.** Studio puts all of it in plain words, with nothing to set up first.
- **Yours to keep.** Open source under the MIT license. Your data lives in standard Postgres, so you are never locked in.

## Try it in a minute

You need Docker. That is all.

```bash
git clone https://github.com/Pawabase/pawabase-instance && cd pawabase-instance
bin/pawabase up
```

Then open Studio at <http://localhost:43519>. `bin/pawabase studio` shows how to sign in.

## Rather not run it yourself?

**[Pawabase Cloud](https://pawabase.com)** gives every project its own private, always-on backend, with backups, updates and monitoring
looked after for you. Same product, no servers.

Prefer to run it on your own server? Host Pawabase on Nobus, a cloud in Lagos:

<p align="center"><a href="https://nobus.io"><img src="badges/dist/host-on-nobus.png" alt="Host Pawabase on Nobus" width="560"></a></p>

## Made by people who care

Pawabase is built by a small team of independent developers, with very little funding and a lot of love. There is no big company behind it,
so every star, bug report, idea and pull request genuinely moves it forward. Thank you for being here.

- Found a bug or have an idea? [Open an issue](https://github.com/Pawabase/pawabase-instance/issues/new/choose).
- Want to help? Read [CONTRIBUTING.md](CONTRIBUTING.md).
- Found something that should stay private? See [SECURITY.md](SECURITY.md).
- Everyone is welcome here: [code of conduct](CODE_OF_CONDUCT.md).

Released under the [MIT license](LICENSE).

<sub>For people who run it: `bin/pawabase help` lists every command, and [docker/README.md](docker/README.md) covers production, scaling, backups and monitoring. Agents and developers: see [AGENTS.md](AGENTS.md).</sub>
