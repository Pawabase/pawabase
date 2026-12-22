# Contributing

Thank you. Pawabase is kept up by a small team, so a clear, small pull request goes a long way.

## Set up

```bash
git clone https://github.com/Pawabase/pawabase-instance && cd pawabase-instance
bin/pawabase up          # the whole instance, with Studio
PAWABASE_STACKS=dev bin/pawabase up   # source mounted, reload on change
bin/pawabase doctor      # if something does not start
```

## Tests

```bash
make test                                   # gatekit and every Python app
cd apps/studio && npm ci && npm test        # Studio (vitest) and: npx tsc --noEmit
```

tablo, flowrun and storage_api test against a throwaway database in the instance's Postgres, so `bin/pawabase up` first and set
`<APP>_TEST_POSTGRES` as the app's tests say.

## Rules of the house

- Apps talk to each other only through the contracts in the internal contracts doc (kept outside this repository): HTTP, JWTs and events. Never import one app from another.
- Postgres only. No SQLite or MySQL branches.
- Imports at the top of the module, not inside functions.
- Studio speaks plainly to builders: no jargon, no decorative badges, colour only where it means something.
- Change the contract and its docs in the same pull request as the code.
- Keep a change to one thing. Say in the description what you ran to check it.

## Pull requests

Branch from `main`, keep the diff focused, add or update tests, and fill in the template. For a bigger idea, open an issue first so we
can agree on the shape before you spend your time.

By contributing you agree that your work is released under the [MIT license](LICENSE).
