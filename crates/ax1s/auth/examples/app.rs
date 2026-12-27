//! Signing up with a password, adding a passkey, and signing in with either.
//!
//! `cargo run -p ax1s-auth --example app`, and open http://localhost:3000

use ax1s_auth::{
    Auth, Halfway, Key, NewPasskey, PASSKEY_JS, Passkey, PasskeyAnswer, Proof, Session, SignedIn,
    SignedOut, Store, Visit, Who, settings,
};
use ax1s_core::{Error, OrError, Result};
use ax1s_http::{Axis, Html, Input, delete, get, options, post};
use serde::Serialize;
use serde_json::Value;
use std::{collections::HashMap, sync::Arc};
use tokio::sync::Mutex;

/// Yours would be a table.
#[derive(Clone, Default)]
struct Users(Arc<Mutex<HashMap<String, String>>>);

#[derive(Input)]
struct Credentials {
    #[check(email)]
    email: String,
    password: String,
}

#[post("/sign-up")]
async fn sign_up(new: Credentials, visit: Visit, auth: Auth, users: Users) -> Result<SignedIn> {
    let hash = auth.passwords.accept(&new.password, &[&new.email]).await?;
    let mut users = users.0.lock().await;
    if users.contains_key(&new.email) {
        return Err(Error::conflict("There is an account with this e-mail."));
    }
    users.insert(new.email.clone(), hash);
    auth.sign_in(new.email, Proof::Password, &visit).await
}

#[post("/sign-in")]
async fn sign_in(form: Credentials, visit: Visit, auth: Auth, users: Users) -> Result<SignedIn> {
    let guess = auth.guess(&form.email, &visit).await?;
    let hash = users.0.lock().await.get(&form.email).cloned();
    let _ = auth.passwords.check(&form.password, hash.as_deref()).await?;
    guess.right().await?;
    auth.sign_in(form.email, Proof::Password, &visit).await
}

#[derive(Input)]
struct Code {
    code: String,
}

#[post("/sign-in/app")]
async fn second(form: Code, half: Halfway, auth: Auth) -> Result<SignedIn> {
    auth.totp.check(&half.user, &form.code).await?;
    auth.prove(&half, Proof::App).await
}

#[post("/passkeys/begin")]
async fn begin(who: Who, auth: Auth) -> Result<Value> {
    who.fresh("10m")?;
    auth.passkeys.begin(who.id(), who.id()).await
}

#[post("/passkeys")]
async fn add(who: Who, auth: Auth, made: ax1s_http::Json<NewPasskey>) -> Result<Passkey> {
    who.fresh("10m")?;
    auth.passkeys.add(who.id(), made.0, "This device").await
}

#[post("/passkeys/ask")]
async fn ask(auth: Auth) -> Result<Value> {
    auth.passkeys.ask(None).await
}

#[post("/passkeys/check")]
async fn check(
    visit: Visit,
    auth: Auth,
    answer: ax1s_http::Json<PasskeyAnswer>,
) -> Result<SignedIn> {
    let used = auth.passkeys.check(answer.0).await?;
    auth.sign_in(used.user, used.proof, &visit).await
}

#[derive(Serialize)]
struct Me {
    user: String,
    devices: Vec<Session>,
    passkeys: Vec<Passkey>,
}

#[get("/me")]
async fn me(who: Who, auth: Auth) -> Result<Me> {
    let (devices, passkeys) =
        (auth.sessions.list(who.id()).await?, auth.passkeys.list(who.id()).await?);
    Ok(Me { user: who.id().into(), devices, passkeys })
}

#[delete("/devices/{id}")]
async fn end(id: String, who: Who, auth: Auth) -> Result<()> {
    auth.sessions.end(who.id(), &id).await?.then_some(()).or_not_found("There is no such device.")
}

#[post("/sign-out")]
async fn sign_out(who: Who, auth: Auth) -> Result<SignedOut> {
    auth.sign_out(&who).await
}

#[get("/passkeys.js")]
async fn script() -> ([(&'static str, &'static str); 1], &'static str) {
    ([("content-type", "text/javascript")], PASSKEY_JS)
}

#[get("/")]
async fn page() -> Html<&'static str> {
    Html(PAGE)
}

#[tokio::main]
async fn main() -> Result {
    let port = std::env::var("PORT").unwrap_or("3000".into());
    let auth = Auth::new(settings! {
        key: Key::random(), // yours: Key::env("APP_KEY")?
        store: Store::memory(),
        url: format!("http://localhost:{port}"),
        name: "Example",
    })?;
    println!("http://localhost:{port}");
    let app = Axis::new(options! {
        routes: [page, script, sign_up, sign_in, second, begin, add, ask, check, me, end, sign_out],
        share: [auth, Users::default()],
    });
    app.listen(format!("127.0.0.1:{port}")).await
}

const PAGE: &str = r#"<!doctype html><meta charset="utf-8"><title>Example</title>
<style>body{font:16px system-ui;max-width:32rem;margin:4rem auto}input,button{font:inherit;padding:.4rem;margin:.2rem 0}pre{white-space:pre-wrap;background:#f4f4f4;padding:1rem}</style>
<h1>Example</h1>
<form id="form"><input name="email" type="email" placeholder="E-mail" autocomplete="username"><br>
<input name="password" type="password" placeholder="Password" autocomplete="current-password"><br>
<button value="/sign-up">Sign up</button> <button value="/sign-in">Sign in</button></form>
<button id="use">Sign in with a passkey</button> <button id="make">Add a passkey</button>
<button id="out">Sign out</button><pre id="show"></pre>
<script type="module">
import { makePasskey, usePasskey } from "/passkeys.js";
const $ = (id) => document.getElementById(id);
const ask = async (path, body, method = "POST") => {
  const answer = await fetch(path, { method, headers: { "content-type": "application/json" }, body: body && JSON.stringify(body) });
  const text = await answer.text();
  if (!answer.ok) throw new Error(JSON.parse(text).message);
  return text ? JSON.parse(text) : null;
};
const show = async () => { $("show").textContent = JSON.stringify(await ask("/me", undefined, "GET").catch((e) => e.message), null, 2); };
const run = (work) => async (event) => { event.preventDefault(); try { await work(event); await show(); } catch (e) { $("show").textContent = e.message; } };
$("form").onsubmit = run((event) => ask(event.submitter.value, Object.fromEntries(new FormData(event.target))));
$("make").onclick = run(async () => ask("/passkeys", await makePasskey(await ask("/passkeys/begin"))));
$("use").onclick = run(async () => ask("/passkeys/check", await usePasskey(await ask("/passkeys/ask"))));
$("out").onclick = run(() => ask("/sign-out"));
show();
</script>"#;
