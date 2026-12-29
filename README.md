<p align="center"><img src="badges/banner.png" alt="Pawabase: your entire application stack, ready to ship" width="100%"></p>

<p align="center"><a href="https://nobus.io"><img src="badges/host-on-nobus.png" alt="Host Pawabase on Nobus" height="44"></a></p>

# Pawabase

**Your entire application stack, ready to ship.**

Every new app starts with the same two months: sign-in, a database, an API, file uploads, live updates, and the job that has to run at midnight. Nobody ever downloaded an app for any of that.

Pawabase is an open-source backend as a service that gives you all of it on day one. Run it on your own server, open the dashboard, and start on the part only you can build.

**Skip the plumbing. Build the part people came for.**

<p align="center"><img src="badges/sdk.png" alt="A few lines of JavaScript that sign someone in, find products and check out" width="100%"></p>

One package on the front end, and everything below is a method away.

```sh
npm install @pawabase/client
```

```js
import { createClient } from "@pawabase/client";

const pawabase = createClient({ url, project, apiKey });
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/sign-in-dark.svg"><img src="badges/icons/sign-in-light.svg" alt="" width="84"></picture>

## Sign-in that is already finished

Passwords, passkeys, magic links, Google, GitHub, a second step, teams and roles. People can create an account in your app this afternoon, and the session looks after itself: it is kept, renewed and shared between tabs without a line from you.

```js
await pawabase.auth.signUp({ email, password });
await pawabase.auth.signInWithPassword({ email, password });

pawabase.auth.signInWithOAuth("github");
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/database-dark.svg"><img src="badges/icons/database-light.svg" alt="" width="84"></picture>

## A database with its API attached

Make a table and it can be read, filtered, searched and written from your app straight away. There are no endpoints to write and nothing to keep in step. Underneath it is plain Postgres, so SQL is always there when you want it, and your data is always yours to take.

```js
const { data } = await pawabase
  .from("products")
  .search("leather bag")
  .lte("price", 50000)
  .order("created_at", "desc")
  .perPage(20);
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/policies-dark.svg"><img src="badges/icons/policies-light.svg" alt="" width="84"></picture>

## Rules you say once

Decide who may see and change what in one place, and every door follows it: the API, files and live updates. The person asking never has to be trusted, because the server already knows what is theirs.

```js
// Ada is signed in, so this only ever returns Ada's orders.
const { data: orders } = await pawabase.from("orders");
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/functions-dark.svg"><img src="badges/icons/functions-light.svg" alt="" width="84"></picture>

## Your own code, on your terms

Some things are only yours: the price, the discount, the checkout. Write them in TypeScript and run them when someone calls, when something happens, or every Monday at nine. Slow work goes to a queue, and what fails is tried again.

```ts
export default async (req: Request, ctx) => {
  const { product_id } = await req.json();

  const [order] = await ctx.sql`
    INSERT INTO orders (owner_id, product_id)
    VALUES (${ctx.user.id}, ${product_id}::uuid)
    RETURNING id`;

  await ctx.queue("send_receipt", { order: order.id });
  return { order: order.id };
};
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/realtime-dark.svg"><img src="badges/icons/realtime-light.svg" alt="" width="84"></picture>

## Live, without the hard part

Chat, presence, a kitchen screen that fills up as orders arrive. Ask for a list once and keep it fresh, or open a channel and talk. When a connection drops, it comes back by itself.

```js
pawabase.realtime.live("orders", { sort: "-created_at" }, ({ data }) => {
  showOrders(data);
});

const room = pawabase.realtime.channel("chat:lobby", { presence: { name: "Ada" } });
await room.subscribe();
await room.send("message", { text: "Hello from Lagos" });
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/files-dark.svg"><img src="badges/icons/files-light.svg" alt="" width="84"></picture>

## Files, from upload to thumbnail

Take a photo from a phone, keep it private or make it public, and serve it at the size the page needs. Store files on your own disk or in any S3 bucket. Your app will not know the difference.

```js
const photos = pawabase.storage.from("photos");

await photos.upload("bag.png", file);
const { url } = await photos.createSignedUrl("bag.png", { expiresIn: 300 });
```

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/mail-dark.svg"><img src="badges/icons/mail-light.svg" alt="" width="84"></picture>

## Email people want to open

Design your messages in Studio, with your colours and your logo, and send them through the provider you already use. Every message is written down, so "I never got it" has an answer.

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/webhooks-dark.svg"><img src="badges/icons/webhooks-light.svg" alt="" width="84"></picture>

## On speaking terms with everything else

Hear from Stripe, Paystack, GitHub, Shopify and Slack, with every signature checked before your code runs. Tell other systems when something happens in yours. If they are down, Pawabase keeps trying, and you can send anything again with one click.

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/studio-dark.svg"><img src="badges/icons/studio-light.svg" alt="" width="84"></picture>

## A dashboard for the whole team

Studio is where all of it comes together: your data, your users, your code and every request, in one calm place. Edit a row, find out why something failed, or see what happened today. It comes with every Pawabase, at no extra cost.

<br>

<picture><source media="(prefers-color-scheme: dark)" srcset="badges/icons/server-dark.svg"><img src="badges/icons/server-light.svg" alt="" width="84"></picture>

## Big enough for launch day, small enough for a side project

Pawabase is one program and one Postgres database. That is the whole list. We gave the pair a single processor core and 512 MB of memory, then ran a busy shop on it for five minutes. It answered 111,346 requests, and none of them failed.

<br>

## Your backend, five minutes from now

You only need Docker. To try it, one command starts Pawabase with its database:

```sh
docker run -p 8000:8000 -v pawabase:/data -e ADMIN_EMAIL=you@example.com -e ADMIN_PASSWORD=choose-a-long-one pawabase/pawabase:2.3.0
```

Keep the `pawabase` volume: your data is in it. Already have Postgres? Use `pawabase/core` with `DATABASE_URL` and `PAWABASE_SECRET`.

For a server, with backups and HTTPS:

```sh
git clone https://github.com/Pawabase/pawabase && cd pawabase/self-hosted
./pawabase.sh setup
./pawabase.sh up
```

Open <http://localhost:8000> and sign in with the `ADMIN_PASSWORD` in `self-hosted/.env`. The address, project and key your app needs are under **Connect**. That's your backend. Go and build something.

Putting it on a real server? [Self-hosted](self-hosted/README.md) covers HTTPS, backups and upgrades, and [Settings](docs/SETTINGS.md) every setting.

## Don't want to run it yourself?

[Pawabase Cloud](https://pawabase.com) hosts Pawabase for you. Prefer your own server? We like [Nobus](https://nobus.io), a cloud in Lagos.

## Who's behind this

A handful of developers with very little money and a lot of care. If Pawabase saves you a weekend, give it a star, tell a friend, or send us an idea. It matters more than you'd think.

## Come and build it with us

Pawabase is growing quickly and there is plenty left to make. If something is broken or missing, [open an issue](https://github.com/Pawabase/pawabase/issues/new/choose). If it is a security problem, please [tell us privately](SECURITY.md).

To work on the code, start with [how it's built](docs/ARCHITECTURE.md) and [where things go](docs/BUILDING.md). Every address is in the [API list](docs/API.md), and the Rust pieces underneath are packages of their own, called [AX1S](crates/ax1s/README.md).

Everyone is welcome, and we ask everyone to be [kind](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE).
