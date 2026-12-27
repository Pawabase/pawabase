# ax1s-auth

Knowing who someone is: passwords, sessions, codes, authenticator apps, passkeys, signed tokens, API keys, and signing in with Google, GitHub and others. Each part works alone. Together they are one `Auth` for your app.

```sh
cargo add ax1s-http ax1s-auth --features ax1s-auth/postgres
```

```rust,no_run
use ax1s_auth::{Auth, Key, Store, Who, settings};
use ax1s_db::Db;
use ax1s_http::{Axis, Result, get, options};

#[get("/me")]
async fn me(who: Who) -> String {
    format!("You are {}", who.id())
}

#[tokio::main]
async fn main() -> Result {
    let db = Db::connect("postgres://localhost/app").await?;
    let auth = Auth::new(settings! {
        key: Key::env("APP_KEY")?,          // openssl rand -base64 32
        store: Store::db(&db).await?,       // or Store::redis(url), Store::memory()
        url: "https://example.com",
    })?;
    Axis::new(options! { routes: [me], share: [db, auth] }).listen("0.0.0.0:3000").await
}
```

`who: Who` is all that a route needs. Without someone who is signed in, the answer is a 401 and your code does not run. Your users stay in your own table: this package only knows their ids.

## Signing in with a password

```rust
use ax1s_auth::{Auth, Proof, SignedIn, SignedOut, Visit, Who};
use ax1s_db::{Db, Row, sql};
use ax1s_http::{Input, Result, post};

#[derive(Input)]
struct Credentials { #[check(email)] email: String, password: String }

#[derive(Row)]
struct User { id: i64, password: String }

#[post("/sign-up")]
async fn sign_up(new: Credentials, visit: Visit, auth: Auth, db: Db) -> Result<SignedIn> {
    let hash = auth.passwords.accept(&new.password, &[&new.email]).await?;
    let email = new.email;
    let id: i64 = db
        .value(sql!("insert into users (email, password) values ({email}, {hash}) returning id"))
        .await?;
    auth.sign_in(id, Proof::Password, &visit).await
}

#[post("/sign-in")]
async fn sign_in(form: Credentials, visit: Visit, auth: Auth, db: Db) -> Result<SignedIn> {
    let guess = auth.guess(&form.email, &visit).await?; // 429 after ten wrong ones
    let email = &form.email;
    let found: Option<User> =
        db.maybe(sql!("select id, password from users where email = {email}")).await?;

    let (user, right) = auth.passwords.of(found, |user| &user.password, &form.password).await?;
    guess.right().await?;
    if let Some(hash) = right.renewed { // it was hashed in an older way
        let id = user.id;
        db.run(sql!("update users set password = {hash} where id = {id}")).await?;
    }
    auth.sign_in(user.id, Proof::Password, &visit).grants(["posts:*"]).await
}

#[post("/sign-out")]
async fn sign_out(who: Who, auth: Auth) -> Result<SignedOut> {
    auth.sign_out(&who).await
}
```

`SignedIn` is an answer that sets the cookie. For an app on a phone, return `signed.as_token()`: the token is in the body then, and comes back as `Authorization: Bearer …`.

Whether there is no such user or the password is wrong, the answer is the same and takes as long. bcrypt (with the feature `bcrypt`) and Django's PBKDF2 are read too, and renewed as people come.

## A second proof

Someone who has an authenticator app is only halfway in after the password. Nothing in `sign_in` changes: the answer says `"second": true`, and `Who` still refuses them.

```rust
use ax1s_auth::{Auth, Halfway, Proof, SignedIn, Who};
use ax1s_http::{Input, Result, post};
use serde_json::{Value, json};

#[derive(Input)]
struct Code { code: String }

#[post("/sign-in/app")]
async fn second(form: Code, half: Halfway, auth: Auth) -> Result<SignedIn> {
    auth.totp.check(&half.user, &form.code).await?;
    auth.prove(&half, Proof::App).await
}

#[post("/app/begin")]
async fn begin(who: Who, auth: Auth) -> Result<Value> {
    who.fresh("10m")?; // did they show who they are just now?
    let setup = auth.totp.begin(who.id(), "ada@example.com").await?;
    Ok(json!({ "picture": setup.qr(), "secret": setup.secret }))
}

#[post("/app/confirm")]
async fn confirm(form: Code, who: Who, auth: Auth) -> Result<Value> {
    auth.totp.confirm(who.id(), &form.code).await?;
    Ok(json!({ "recovery": auth.recovery.make(who.id()).await? })) // ten codes, shown once
}
```

`auth.prove` also is for asking again: `who.fresh("10m")` fails with the code `prove_again`, your page asks for the password, and `auth.prove(who.session()?, Proof::Password)` makes it fresh.

## Codes and links

```rust
# async fn run(auth: ax1s_auth::Auth, visit: ax1s_auth::Visit, email: String, typed: String) -> ax1s_core::Result {
use ax1s_auth::Proof;

let code = auth.codes.make("sign-in", &email).await?;      // 482913: send it yourself
auth.codes.check("sign-in", &email, &typed).await?;        // five tries, ten minutes, once
let signed = auth.sign_in(42, Proof::Sent, &visit).await?;

let token = auth.links.make("new-password", "1h", &42).await?;   // for a link in an e-mail
let user: i64 = auth.links.open("new-password", token.show()).await?;
auth.sign_out_everywhere(user, None).await?;
# Ok(()) }
```

## Passkeys

```rust
use ax1s_auth::{Auth, NewPasskey, Passkey, PasskeyAnswer, SignedIn, Visit, Who};
use ax1s_http::{Json, Result, post};
use serde_json::Value;

#[post("/passkeys/begin")]
async fn begin(who: Who, auth: Auth) -> Result<Value> {
    who.fresh("10m")?;
    auth.passkeys.begin(who.id(), "ada@example.com").await
}

#[post("/passkeys")]
async fn add(who: Who, auth: Auth, made: Json<NewPasskey>) -> Result<Passkey> {
    auth.passkeys.add(who.id(), made.0, "My phone").await
}

#[post("/passkeys/ask")]
async fn ask(auth: Auth) -> Result<Value> {
    auth.passkeys.ask(None).await
}

#[post("/passkeys/check")]
async fn check(visit: Visit, auth: Auth, answer: Json<PasskeyAnswer>) -> Result<SignedIn> {
    let used = auth.passkeys.check(answer.0).await?;
    auth.sign_in(used.user, used.proof, &visit).await
}
```

In the page, with `PASSKEY_JS` served as a script:

```js
import { makePasskey, usePasskey } from "/passkeys.js";

await post("/passkeys", await makePasskey(await post("/passkeys/begin")));
await post("/passkeys/check", await usePasskey(await post("/passkeys/ask")));
```

`cargo run -p ax1s-auth --example app` is a small page with all of this.

## Google, GitHub and others

With the feature `oauth`:

```rust
use ax1s_auth::{Auth, Away, Came, Proof, Provider, Settings, Visit, settings};
use ax1s_http::{Response, Result, get};

fn providers(settings: Settings) -> Settings {
    settings.providers([
        Provider::google("id", "secret"),
        Provider::github("id", "secret"),
        Provider::open("work", "https://login.my-company.com", "id", "secret"),
    ])
}

#[get("/sign-in/with/{provider}")]
async fn go(provider: String, auth: Auth) -> Result<Away> {
    auth.oauth.begin(&provider, "/dashboard").await
}

#[get("/sign-in/callback")]
async fn back(came: Came, visit: Visit, auth: Auth) -> Result<Response> {
    let profile = came.profile; // provider, id, email, email_checked, name, picture
    let user = find_or_make(&profile.provider, &profile.id).await?;
    let signed = auth.sign_in(user, Proof::Provider(profile.provider), &visit).await?;
    Ok(signed.then(&came.next))
}
# async fn find_or_make(_: &str, _: &str) -> Result<i64> { Ok(1) }
```

Ready to use: Google, Microsoft, Apple, GitHub, GitLab, Discord, Facebook, LinkedIn, Slack, Spotify and X. `Provider::open` takes any service with OpenID Connect by its address, and `Provider::custom` any other with OAuth 2.

Find people by `provider` and `id`. Only trust an e-mail address when `email_checked` is true: otherwise anyone can write yours into their profile and get your account.

## Programs

```rust
# async fn run(auth: ax1s_auth::Auth, body: &[u8], header: &str) -> ax1s_core::Result {
use ax1s_auth::Signature;

// API keys. `Who` takes them, and only for what they may do.
let (key, text) = auth.keys.make(42, "Reports", ["reports:read"], None).await?;

// Signed tokens that last minutes, and how to get the next.
let pair = auth.refresh.start(42, ["posts:read"]).await?;
let next = auth.refresh.next(pair.refresh_token.show()).await?;

// Messages from another server.
Signature::new("the secret that both know, of 32 letters")?.check(b"", body, header)?;
# Ok(()) }
```

A refresh token that comes back after it was used was stolen: everything from that sign-in is over then. `RemoteKeys` checks tokens that Auth0, Keycloak, Clerk or Cognito signed. `Pairing` signs in a television or a command line with the phone.

## What someone may do

```rust
use ax1s_auth::{Guard, Roles, Who};
use ax1s_http::{Result, delete, get, routes};

#[delete("/posts/{id}")]
async fn remove(id: i64, who: Who) -> Result<()> {
    who.need("posts:delete")?; // 403
    Ok(())
}

#[get("/users")]
async fn users() -> &'static str { "…" }

let admin = routes![users].wrap(Guard::can("admin:*").two());

let roles = Roles::new()
    .role("reader", ["posts:read"])
    .role("editor", ["@reader", "posts:*", "!posts:delete"]);
assert!(roles.grants(["editor"]).allow("posts:write"));
```

Give them with `auth.sign_in(…).grants(roles.grants(["editor"]))`. They are kept with the session, so no request has to look for them. When they change: `auth.sessions.allow(user, …)`.

## One part alone

Nothing here needs `Auth`, or `ax1s-http`. In any program:

```rust
# tokio::runtime::Runtime::new().unwrap().block_on(async {
use ax1s_auth::{Passwords, Session, Sessions, Store};

let passwords = Passwords::new();
let hash = passwords.hash("lamp river seven").await?;

let sessions = Sessions::new(&Store::memory()).stay("7d");
let (session, token) = sessions.start(Session::of(42)).await?;
assert_eq!(sessions.find(token.show()).await?.unwrap().user, "42");
# ax1s_core::Result::<()>::Ok(()) }).unwrap();
```

## What it does for you

- **A stolen database opens nothing.** Tokens and keys are kept as hashes, short codes as hashes made with your key, and the secrets of authenticator apps locked with it.
- **Other sites cannot use the cookie.** Scripts cannot read it, and what changes something has to come from a page of yours. `origins` adds more.
- **Everything that works once does so once**, also when a hundred ask at the same moment, on ten servers.
- **Guessing ends**: for passwords, codes, apps, recovery codes and pairing.
- **Keys can change.** `Key::new(…)?.older(…)?` still opens what the old one locked, and `Tokens` has the same.

## Good to know

- It sends nothing. You get the code or link, and send it.
- Behind a proxy, set `ip_header`, or everyone has the same address when guesses are counted. Only use a header that your proxy always writes itself.
- Signed tokens cannot be taken back before they are over. Sessions can.
- It is not there for SAML, LDAP or client certificates, and it does not make your app a service that others sign in with.
- Who made a passkey is not checked (attestation).

| Feature | |
| --- | --- |
| `http`, `password`, `qr` | on unless you turn them off |
| `oauth` | other services, `RemoteKeys`, and `Breaches` for leaked passwords |
| `bcrypt` | reads bcrypt hashes |
| `redis`, `tls`, `postgres`, `mysql`, `sqlite` | where it is kept |
