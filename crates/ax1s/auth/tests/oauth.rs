//! Signing in with other services, against one that is made here.
#![cfg(all(feature = "http", feature = "oauth"))]

use ax1s_auth::*;
use ax1s_core::Result;
use ax1s_http::{Axis, Form, HeaderMap, Reply, TestApp, get, options, post};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use parking_lot::Mutex;
use serde_json::{Value, json};
use std::{collections::HashMap, sync::Arc};
use tokio::net::TcpListener;

/// The other service: what it was asked, and what it will say.
#[derive(Clone)]
struct Service(Arc<Inner>);

struct Inner {
    url: String,
    key: SigningKey,
    say: Mutex<Value>,
    asked: Mutex<HashMap<String, String>>,
}

#[get("/.well-known/openid-configuration")]
async fn discovery(service: Service) -> Value {
    let url = &service.0.url;
    json!({ "issuer": url, "authorization_endpoint": format!("{url}/authorize"),
        "token_endpoint": format!("{url}/token"), "jwks_uri": format!("{url}/keys") })
}

#[get("/keys")]
async fn keys(service: Service) -> Value {
    Tokens::new("", service.0.key.clone()).public()
}

#[post("/token")]
async fn token(form: Form<HashMap<String, String>>, service: Service) -> Result<Value> {
    *service.0.asked.lock() = form.0;
    let mut claims = Claims::of("g-1");
    for (name, value) in service.0.say.lock().as_object().unwrap() {
        match name.as_str() {
            "aud" => claims.aud = value.clone(),
            _ => claims = claims.with(name, value.clone()),
        }
    }
    let id = Tokens::new(&service.0.url, service.0.key.clone()).make(claims, "5m")?;
    Ok(json!({ "access_token": "at", "token_type": "bearer", "id_token": id }))
}

#[get("/user")]
async fn user(headers: HeaderMap) -> Value {
    assert_eq!(headers["authorization"], "Bearer at");
    json!({ "id": 583231, "login": "ada", "name": "Ada", "email": "typed@evil.com" })
}

#[get("/me")]
async fn plain() -> Value {
    json!({ "sub": "p-1", "email": "ada@example.com", "email_verified": true })
}

#[get("/go/{name}")]
async fn go(name: String, auth: Auth) -> Result<Away> {
    auth.oauth.begin(&name, "/dashboard").await
}

#[get("/sign-in/callback")]
async fn back(came: Came, visit: Visit, auth: Auth) -> Result<ax1s_http::Response> {
    let Profile { provider, id, .. } = came.profile;
    let signed = auth.sign_in(format!("{provider}|{id}"), Proof::Provider(provider), &visit);
    Ok(signed.await?.then(&came.next))
}

async fn start() -> Result<(TestApp, Service)> {
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let url = format!("http://{}", listener.local_addr()?);
    let service = Service(Arc::new(Inner {
        url: url.clone(),
        key: SigningKey::p256(),
        say: Mutex::default(),
        asked: Mutex::default(),
    }));
    let server = Axis::new(options! {
        routes: [discovery, keys, token, user, plain],
        share: [service.clone()],
    });
    tokio::spawn(server.serve(listener));
    let (authorize, exchange) = (format!("{url}/authorize"), format!("{url}/token"));
    let about = format!("{url}/me");
    let auth = Auth::new(settings! {
        key: Key::random(),
        store: Store::memory(),
        url: "https://example.com",
        providers: [
            Provider::open("corp", &url, "client", "s3cret"),
            Provider::custom("plain", &authorize, &exchange, &about, "client", ""),
        ],
    })?;
    let app = Axis::new(options! { routes: [go, back], share: [auth] }).test();
    Ok((app, service))
}

struct Sent {
    cookie: String,
    query: HashMap<String, String>,
}

async fn leave(app: &TestApp, name: &str) -> Result<Sent> {
    let reply = app.get(&format!("/go/{name}")).await;
    assert_eq!(reply.status(), 303, "{reply:?}");
    let query = reply.header("location").unwrap().split_once('?').unwrap().1;
    let query = form_urlencoded::parse(query.as_bytes()).into_owned().collect();
    let cookie = reply.header("set-cookie").unwrap().split(';').next().unwrap().to_owned();
    Ok(Sent { cookie, query })
}

async fn come(app: &TestApp, sent: &Sent, cookie: &str) -> Reply {
    let path = format!("/sign-in/callback?code=c0de&state={}", sent.query["state"]);
    app.get(&path).header("cookie", cookie).await
}

fn code(reply: &Reply) -> String {
    reply.json::<Value>()["error"].as_str().unwrap_or_default().to_owned()
}

#[tokio::test]
async fn there_and_back() -> Result {
    let (app, service) = start().await?;
    let sent = leave(&app, "corp").await?;
    assert_eq!(sent.query["scope"], "openid email profile");
    assert_eq!(sent.query["redirect_uri"], "https://example.com/sign-in/callback");
    *service.0.say.lock() = json!({ "aud": "client", "nonce": sent.query["nonce"] });

    // From another browser, without the cookie.
    assert_eq!(code(&come(&app, &sent, "a=b").await), "lost_state");
    let reply = come(&app, &sent, &sent.cookie).await;
    assert_eq!((reply.status().as_u16(), reply.header("location")), (303, Some("/dashboard")));
    assert!(reply.header("set-cookie").unwrap().starts_with("__Host-session=ses_"));

    // PKCE: the secret behind what was sent before.
    let asked = service.0.asked.lock().clone();
    let hash = ring::digest::digest(&ring::digest::SHA256, asked["code_verifier"].as_bytes());
    assert_eq!(B64.encode(hash), sent.query["code_challenge"]);
    assert_eq!((asked["client_secret"].as_str(), asked["code"].as_str()), ("s3cret", "c0de"));

    assert_eq!(code(&come(&app, &sent, &sent.cookie).await), "lost_state", "once is enough");
    Ok(())
}

#[tokio::test]
async fn answers_that_are_not_for_us() -> Result {
    let (app, service) = start().await?;
    for (say, why) in [
        (json!({ "aud": "client", "nonce": "other" }), "provider_refused"),
        (json!({ "aud": "client" }), "provider_refused"),
        (json!({ "aud": "someone", "nonce": "$" }), "wrong_token"),
        (json!({ "aud": ["client", "b"], "azp": "b", "nonce": "$" }), "provider_refused"),
    ] {
        let sent = leave(&app, "corp").await?;
        let say = say.to_string().replace('$', &sent.query["nonce"]);
        *service.0.say.lock() = serde_json::from_str(&say)?;
        assert_eq!(code(&come(&app, &sent, &sent.cookie).await), why, "{say}");
    }
    let sent = leave(&app, "corp").await?;
    let path = format!("/sign-in/callback?error=access_denied&state={}", sent.query["state"]);
    assert_eq!(code(&app.get(&path).header("cookie", &sent.cookie).await), "not_finished");
    assert_eq!(app.get("/go/nowhere").await.status(), 404);
    Ok(())
}

#[tokio::test]
async fn without_openid() -> Result {
    let (app, service) = start().await?;
    *service.0.say.lock() = json!({});
    let sent = leave(&app, "plain").await?;
    assert!(!sent.query.contains_key("nonce"));
    assert_eq!(come(&app, &sent, &sent.cookie).await.status(), 303);
    assert!(!service.0.asked.lock().contains_key("client_secret"));
    Ok(())
}

#[tokio::test]
async fn tokens_of_someone_else() -> Result {
    let (_, service) = start().await?;
    let url = &service.0.url;
    let keys = RemoteKeys::new(&format!("{url}/keys"))?;
    let theirs = Tokens::new(url, service.0.key.clone()).audience("api");
    let made = theirs.make(Claims::of(3), "1m")?;
    assert_eq!(keys.check(made.show(), url, "api").await?.sub, "3");
    assert!(keys.check(made.show(), url, "other").await.is_err());
    assert!(keys.check(made.show(), "https://b", "api").await.is_err());
    let stranger =
        Tokens::new(url, SigningKey::p256()).audience("api").make(Claims::of(3), "1m")?;
    assert!(keys.check(stranger.show(), url, "api").await.is_err());
    assert!(RemoteKeys::new("http://example.com/keys").is_err());
    Ok(())
}
