//! Signing in with an app around it.
#![cfg(all(feature = "http", feature = "password"))]

use ax1s_auth::*;
use ax1s_core::{IntoDuration, Result};
use ax1s_http::{Axis, Input, Reply, TestApp, delete, get, options, post, routes};
use serde_json::{Value, json};
use std::sync::OnceLock;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Input)]
struct SignInForm {
    email: String,
    password: String,
}

#[derive(Input)]
struct CodeForm {
    code: String,
}

#[derive(Clone)]
struct User {
    id: i64,
    email: String,
    hash: String,
}

#[derive(Clone)]
struct Users(Vec<User>);

#[post("/sign-in")]
async fn sign_in(form: SignInForm, visit: Visit, auth: Auth, users: Users) -> Result<SignedIn> {
    let guess = auth.guess(&form.email, &visit).await?;
    let found = users.0.into_iter().find(|user| user.email == form.email);
    let (user, _) = auth.passwords.of(found, |user| &user.hash, &form.password).await?;
    guess.right().await?;
    auth.sign_in(user.id, Proof::Password, &visit).grants(["posts:*"]).await
}

#[post("/token")]
async fn token(visit: Visit, auth: Auth) -> Result<SignedIn> {
    Ok(auth.sign_in(9, Proof::Sent, &visit).await?.as_token())
}

#[post("/second")]
async fn second(form: CodeForm, half: Halfway, auth: Auth) -> Result<SignedIn> {
    auth.totp.check(&half.user, &form.code).await?;
    auth.prove(&half, Proof::App).await
}

#[get("/me")]
async fn me(who: Who) -> Value {
    json!({ "id": who.id(), "write": who.can("posts:write"), "actor": who.actor() })
}

#[get("/maybe")]
async fn maybe(who: Option<Who>) -> String {
    who.map_or("nobody".into(), |who| who.id().into())
}

#[post("/posts")]
async fn write(who: Who) -> Result<&'static str> {
    who.need("posts:write")?;
    Ok("written")
}

#[delete("/account")]
async fn remove(who: Who) -> Result<&'static str> {
    who.fresh("10m")?;
    who.two()?;
    Ok("gone")
}

#[post("/sign-out")]
async fn sign_out(who: Who, auth: Auth) -> Result<SignedOut> {
    auth.sign_out(&who).await
}

#[post("/act-as/{id}")]
async fn act_as(id: i64, who: Who, visit: Visit, auth: Auth) -> Result<SignedIn> {
    auth.act_as(&who, id, &visit).await
}

#[get("/secret")]
async fn secret(who: Who) -> String {
    who.id().into()
}

fn hash() -> &'static str {
    static HASH: OnceLock<String> = OnceLock::new();
    HASH.get_or_init(|| {
        std::thread::spawn(|| {
            let runtime = tokio::runtime::Builder::new_current_thread().build().unwrap();
            runtime.block_on(cheap().hash("lamp river seven")).unwrap()
        })
        .join()
        .unwrap()
    })
}

fn cheap() -> Passwords {
    Passwords::new().cost("8kb", 1)
}

fn app() -> Result<(TestApp, Auth)> {
    let auth = Auth::new(settings! {
        key: Key::random(),
        store: Store::memory(),
        url: "https://example.com",
        name: "Example",
        origins: ["https://app.example.com"],
        passwords: cheap(),
        api_keys: "ex",
    })?;
    let user = User { id: 42, email: "ada@example.com".into(), hash: hash().into() };
    let app = Axis::new(options! {
        routes: [sign_in, token, second, me, maybe, write, remove, sign_out, act_as],
        groups: { "/admin": routes![secret].wrap(Guard::can("admin:read")) },
        share: [auth.clone(), Users(vec![user])],
    });
    Ok((app.test(), auth))
}

fn cookie(reply: &Reply) -> String {
    let line = reply.header("set-cookie").expect("a cookie");
    line.split(';').next().unwrap().to_owned()
}

fn code(reply: &Reply) -> String {
    reply.json::<Value>()["error"].as_str().unwrap_or_default().to_owned()
}

async fn enter(app: &TestApp) -> Reply {
    let form = json!({ "email": "ada@example.com", "password": "lamp river seven" });
    app.post("/sign-in").json(&form).await
}

#[tokio::test]
async fn in_and_out() -> Result {
    let (app, auth) = app()?;
    assert_eq!(app.get("/me").await.status(), 401);
    assert_eq!(app.get("/maybe").await.text(), "nobody");

    let reply = enter(&app).await;
    assert_eq!(reply.json::<Value>(), json!({ "user": "42", "second": false }));
    let line = reply.header("set-cookie").unwrap();
    assert!(line.starts_with("__Host-session=ses_"), "{line}");
    assert!(line.ends_with("; Path=/; Max-Age=2592000; SameSite=Lax; Secure; HttpOnly"), "{line}");
    assert_eq!(reply.header("cache-control"), Some("no-store"));
    let cookie = cookie(&reply);
    let me = app.get("/me").header("cookie", &cookie).await;
    assert_eq!(me.json::<Value>(), json!({ "id": "42", "write": true, "actor": null }));
    assert_eq!(auth.sessions.list(42).await?[0].ip.as_deref(), Some("127.0.0.1"));

    let reply = app.post("/sign-out").header("cookie", &cookie).await;
    assert!(reply.header("set-cookie").unwrap().contains("Max-Age=0"));
    assert_eq!(app.get("/me").header("cookie", &cookie).await.status(), 401);
    Ok(())
}

#[tokio::test]
async fn other_sites_cannot_use_the_cookie() -> Result {
    let (app, _) = app()?;
    let cookie = cookie(&enter(&app).await);
    let post =
        |name: &str, value: &str| app.post("/posts").header("cookie", &cookie).header(name, value);
    for (name, value, status) in [
        ("sec-fetch-site", "same-origin", 200),
        ("sec-fetch-site", "cross-site", 403),
        ("sec-fetch-site", "same-site", 403),
        ("origin", "https://example.com", 200),
        ("origin", "https://app.example.com", 200),
        ("origin", "https://evil.com", 403),
        ("origin", "null", 403),
        ("x-other", "", 200),
    ] {
        assert_eq!(post(name, value).await.status(), status, "{name}: {value}");
    }
    // Reading is fine, and a WebSocket is not only reading.
    let get = || app.get("/me").header("cookie", &cookie).header("origin", "https://evil.com");
    assert_eq!(get().await.status(), 200);
    assert_eq!(get().header("upgrade", "websocket").await.status(), 403);
    Ok(())
}

#[tokio::test]
async fn the_second_proof() -> Result {
    let (app, auth) = app()?;
    let setup = auth.totp.begin(42, "ada@example.com").await?;
    let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs();
    auth.totp.confirm(42, &totp_code(setup.bytes(), now)).await?;

    let reply = enter(&app).await;
    assert_eq!(reply.json::<Value>()["second"], true);
    let half = cookie(&reply);
    assert_eq!(code(&app.get("/me").header("cookie", &half).await), "second_proof");
    let post =
        |value: &str| app.post("/second").header("cookie", &half).json(&json!({ "code": value }));
    assert_eq!(code(&post("000000").await), "wrong_code");
    assert!(auth.sessions.list(42).await?.is_empty(), "nobody is signed in yet");

    let reply = post(&totp_code(setup.bytes(), now + 30)).await;
    assert_eq!(reply.json::<Value>()["second"], false);
    let whole = cookie(&reply);
    assert_ne!(whole, half);
    assert_eq!(app.get("/me").header("cookie", &half).await.status(), 401);
    assert_eq!(app.delete("/account").header("cookie", &whole).await.text(), "gone");
    assert_eq!(auth.sessions.list(42).await?.len(), 1);

    // Signed in already.
    let again = app.post("/second").header("cookie", &whole).json(&json!({ "code": "1" })).await;
    assert_eq!(again.status(), 409);
    Ok(())
}

#[tokio::test]
async fn programs() -> Result {
    let (app, auth) = app()?;
    let get =
        |path: &str, token: &str| app.get(path).header("authorization", format!("Bearer {token}"));
    let token = app.post("/token").await;
    assert_eq!(token.header("set-cookie"), None);
    let token = token.json::<Value>()["token"].as_str().unwrap().to_owned();
    assert_eq!(get("/me", &token).await.json::<Value>()["id"], "9");

    let (_, key) = auth.keys.make(5, "CI", ["admin:read"], None).await?;
    assert_eq!(get("/admin/secret", key.show()).await.text(), "5");
    let reply = app.get("/admin/secret").header("x-api-key", key.show()).await;
    assert_eq!(reply.text(), "5");
    let reply = app.delete("/account").header("x-api-key", key.show()).await;
    assert_eq!(code(&reply), "needs_session");

    let pair = auth.refresh.start(6, ["posts:write"]).await?;
    assert_eq!(get("/me", pair.access_token.show()).await.json::<Value>()["id"], "6");
    assert_eq!(code(&get("/admin/secret", pair.access_token.show()).await), "not_allowed");
    assert_eq!(get("/me", pair.refresh_token.show()).await.status(), 401);

    // A wrong token is not saved by a good cookie.
    let cookie = cookie(&enter(&app).await);
    assert_eq!(get("/me", "nonsense").header("cookie", cookie).await.status(), 401);
    Ok(())
}

#[tokio::test]
async fn guessing_ends() -> Result {
    let (app, _) = app()?;
    let guess = |password: &str| {
        app.post("/sign-in").json(&json!({ "email": "ada@example.com", "password": password }))
    };
    for _ in 0..9 {
        assert_eq!(code(&guess("wrong").await), "wrong_password");
    }
    assert_eq!(enter(&app).await.status(), 200, "the tenth is right, and it starts anew");
    for _ in 0..10 {
        assert_eq!(guess("wrong").await.status(), 401);
    }
    let reply = enter(&app).await;
    assert_eq!(reply.status(), 429);
    assert!(reply.json::<Value>()["details"]["retry_after"].as_i64().unwrap() > 800);
    // Someone elsewhere can still come in.
    let form = json!({ "email": "ada@example.com", "password": "lamp river seven" });
    let reply = app.post("/sign-in").json(&form).from("10.0.0.1:1".parse()?).await;
    assert_eq!(reply.status(), 200);
    Ok(())
}

#[tokio::test]
async fn acting_as_someone() -> Result {
    let (app, auth) = app()?;
    let cookie_of = cookie(&enter(&app).await);
    let reply = app.post("/act-as/7").header("cookie", &cookie_of).await;
    let acting = cookie(&reply);
    let me = app.get("/me").header("cookie", &acting).await.json::<Value>();
    assert_eq!(me, json!({ "id": "7", "write": false, "actor": "42" }));
    assert_eq!(app.post("/act-as/8").header("cookie", &acting).await.status(), 403);
    // They did not show that they are 7.
    assert_eq!(code(&app.delete("/account").header("cookie", &acting).await), "prove_again");
    let until = auth.sessions.list(7).await?[0].until.unwrap();
    let left = until - auth.sessions.list(7).await?[0].created;
    assert!(left <= "61m".into_duration().as_millis() as i64);
    Ok(())
}

#[test]
fn settings_that_cannot_be() {
    let make =
        |url: &str| Auth::new(settings! { key: Key::random(), store: Store::memory(), url: url });
    for bad in ["example.com", "http://example.com", "https://example.com/app", "ftp://a", ""] {
        assert!(make(bad).is_err(), "{bad}");
    }
    assert!(make("https://example.com/").is_ok() && make("http://localhost:3000").is_ok());
    assert!(Auth::new(settings! { url: "https://example.com" }).is_err());
}
