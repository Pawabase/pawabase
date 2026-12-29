//! What the tests share: a project with sign-in, a mail server that keeps what it gets, and someone else's sign-in.
#![allow(dead_code)]

use ax1s_db::{Record, Sql};
use ax1s_http::{Axis, Form, Json, get, options, post};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use pawabase::engine::{
    App,
    settings::Settings,
    testing::{self, Answer, Client, PUBLISHABLE, SECRET},
};
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    net::TcpListener,
};

pub const PASSWORD: &str = "correct horse battery";
pub struct Project {
    pub app: Arc<App>,
    pub client: Client,
    pub admin: Client,
    pub mail: Inbox,
}

/// A project that cannot send mail, so nobody has to confirm anything.
pub async fn quiet(name: &str) -> Project {
    let app = testing::app(name, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS]).await;
    project(app, Inbox::default()).await
}
/// The same, with other settings of the server.
pub async fn quiet_with(name: &str, change: impl FnOnce(&mut Settings)) -> Project {
    drop(testing::app(name, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS]).await);
    let mut settings = testing::settings(name);
    change(&mut settings);
    let app = App::open(settings, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS])
        .await
        .unwrap();
    project(app, Inbox::default()).await
}
/// Another server on the same database, asking `dns` for records.
pub async fn again(p: &Project, dns: std::net::SocketAddr) -> Project {
    let mut settings = p.app.settings.clone();
    settings.dns_servers = vec![dns];
    let app = App::open(settings, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS])
        .await
        .unwrap();
    project(app, Inbox::default()).await
}
/// One that can.
pub async fn with_mail(name: &str) -> Project {
    drop(testing::app(name, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS]).await);
    let mail = Inbox::default();
    let settings = pawabase::engine::settings::Settings {
        smtp_url: Some(format!("smtp://127.0.0.1:{}", mail.serve().await)),
        mail_from: Some("App <app@example.com>".into()),
        ..testing::settings(name)
    };
    let app = App::open(settings, &[pawabase::auth::MIGRATIONS, pawabase::mail::MIGRATIONS])
        .await
        .unwrap();
    project(app, mail).await
}
async fn project(app: Arc<App>, mail: Inbox) -> Project {
    let router = pawabase::auth::install(&app)
        .await
        .unwrap()
        .with(pawabase::mail::install(&app).await.unwrap());
    app.work();
    let client = Client::new(&app, router, PUBLISHABLE);
    let admin = client.with(SECRET, None);
    let project = Project { app, client, admin, mail };
    project.set(json!({"site_url": "https://app.example.com", "redirect_urls": ["https://other.example.com/in"]})).await;
    project
}
impl Project {
    pub async fn set(&self, settings: Value) {
        let answer = self.admin.ask("PATCH", "/auth/v1/manage/settings", settings).await;
        assert_eq!(answer.status, 200, "{}", answer.json());
    }
    pub fn token(&self, session: &Value) -> Client {
        self.client.with(
            PUBLISHABLE,
            Some(
                session["access_token"].as_str().unwrap_or_else(|| panic!("no token in {session}")),
            ),
        )
    }
    /// Someone new, as the admin makes them, signed in.
    pub async fn person(&self, email: &str) -> (Value, Client) {
        let made = self
            .admin
            .post(
                "/auth/v1/manage/users",
                json!({"email": email, "password": PASSWORD, "email_verified": true}),
            )
            .await;
        assert_eq!(made.status, 201, "{}", made.json());
        let session = self.sign_in(email, PASSWORD).await;
        assert_eq!(session.status, 200, "{}", session.json());
        let client = self.token(&session.json());
        (session.json(), client)
    }
    pub async fn sign_in(&self, email: &str, password: &str) -> Answer {
        self.client
            .post(
                "/auth/v1/token",
                json!({"grant_type": "password", "email": email, "password": password}),
            )
            .await
    }
    pub async fn refresh(&self, token: &Value) -> Answer {
        self.client
            .post("/auth/v1/token", json!({"grant_type": "refresh_token", "refresh_token": token}))
            .await
    }
    pub async fn count(&self, sql: &str) -> i64 {
        self.app.db.one::<Record>(Sql::raw(sql)).await.unwrap().get(0)
    }
    pub async fn run(&self, sql: &str) {
        self.app.db.script(sql).await.unwrap();
    }
}
/// What went wrong, in one word.
pub fn code(answer: &Answer) -> String {
    answer.json()["error"].as_str().unwrap_or_default().to_owned()
}

#[derive(Clone, Default)]
pub struct Inbox(Arc<Mutex<Vec<(String, String)>>>);
impl Inbox {
    async fn serve(&self) -> u16 {
        let door = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = door.local_addr().unwrap().port();
        let kept = self.0.clone();
        tokio::spawn(async move {
            while let Ok((line, _)) = door.accept().await {
                let kept = kept.clone();
                tokio::spawn(async move {
                    let (read, mut write) = line.into_split();
                    let (mut lines, mut to) = (BufReader::new(read).lines(), String::new());
                    write.write_all(b"220 hi\r\n").await?;
                    while let Some(said) = lines.next_line().await? {
                        let upper = said.to_ascii_uppercase();
                        if let Some(address) = upper.strip_prefix("RCPT TO:<") {
                            to = address.split('>').next().unwrap().to_ascii_lowercase();
                        }
                        if upper == "DATA" {
                            write.write_all(b"354 go on\r\n").await?;
                            let mut body = String::new();
                            while let Some(part) = lines.next_line().await? {
                                if part == "." {
                                    break;
                                }
                                body.push_str(&part);
                                body.push_str("\r\n");
                            }
                            kept.lock().unwrap().push((to.clone(), plain(&body)));
                        }
                        if upper == "QUIT" {
                            write.write_all(b"221 bye\r\n").await?;
                            break;
                        }
                        write.write_all(b"250 ok\r\n").await?;
                    }
                    std::io::Result::Ok(())
                });
            }
        });
        port
    }
    /// The next mail to an address; there has to be one.
    pub async fn next(&self, to: &str) -> String {
        self.wait(to, Duration::from_secs(8)).await.unwrap_or_else(|| panic!("no mail to {to}"))
    }
    pub async fn wait(&self, to: &str, long: Duration) -> Option<String> {
        let until = tokio::time::Instant::now() + long;
        while tokio::time::Instant::now() < until {
            {
                let mut all = self.0.lock().unwrap();
                if let Some(at) = all.iter().position(|(who, _)| who == to) {
                    return Some(all.remove(at).1);
                }
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        None
    }
}
/// The text of a mail with a text and an HTML half.
fn plain(raw: &str) -> String {
    let (head, body) = match raw.split_once("Content-Type: text/plain") {
        Some((_, rest)) => rest.split_once("\r\n\r\n").unwrap(),
        None => raw.split_once("\r\n\r\n").unwrap(),
    };
    let body = body.split("\r\n--").next().unwrap();
    let head = if raw.contains("text/plain") { head.to_owned() } else { raw.to_owned() }
        .to_ascii_lowercase();
    if head.contains("base64") {
        return String::from_utf8(
            base64::engine::general_purpose::STANDARD.decode(body.replace("\r\n", "")).unwrap(),
        )
        .unwrap();
    }
    if !head.contains("quoted-printable") {
        return body.to_owned();
    }
    let body = body.replace("=\r\n", "");
    let mut parts = body.split('=');
    let mut out = parts.next().unwrap().as_bytes().to_vec();
    for part in parts {
        out.push(u8::from_str_radix(&part[..2], 16).unwrap());
        out.extend(part[2..].as_bytes());
    }
    String::from_utf8(out).unwrap()
}
pub fn link_token(mail: &str) -> String {
    mail.split("token=")
        .nth(1)
        .unwrap_or_else(|| panic!("no link in {mail}"))
        .split(|c: char| !(c.is_ascii_alphanumeric() || c == '-' || c == '_'))
        .next()
        .unwrap()
        .to_owned()
}
pub fn digits(mail: &str) -> String {
    mail.split(|c: char| !c.is_ascii_digit())
        .find(|w| w.len() == 6)
        .unwrap_or_else(|| panic!("no code in {mail}"))
        .to_owned()
}

pub const KEY: &str = include_str!("test-key.pem");
pub const KEY_X: &str = "qiv9mvg8vqyZVOIp4zLVYbUQDNzcTKnm9LjKJvyLghw";
pub const KEY_Y: &str = "ChtBwbfBlAG2V53y1vHHj3EoIHw-xezekZj7EoEELko";
pub fn signed(claims: &Value, kid: &str) -> String {
    let mut head = jsonwebtoken::Header::new(jsonwebtoken::Algorithm::ES256);
    head.kid = Some(kid.into());
    jsonwebtoken::encode(
        &head,
        claims,
        &jsonwebtoken::EncodingKey::from_ec_pem(KEY.as_bytes()).unwrap(),
    )
    .unwrap()
}
/// Someone else's sign-in, speaking OpenID Connect. It says what the test tells it to, and keeps what it was asked.
#[derive(Clone, Default)]
pub struct Idp {
    pub address: String,
    pub says: Arc<Mutex<Value>>,
    pub asked: Arc<Mutex<Vec<HashMap<String, String>>>>,
}
impl Idp {
    pub async fn start() -> Self {
        let door = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let idp = Self {
            address: format!("http://127.0.0.1:{}", door.local_addr().unwrap().port()),
            ..Default::default()
        };
        let (at, me) = (idp.address.clone(), idp.clone());
        let app = Axis::new(options! { routes: [
            get("/.well-known/openid-configuration", move || { let at = at.clone(); async move { Json(json!({"issuer": at, "authorization_endpoint": format!("{at}/authorize"), "token_endpoint": format!("{at}/token"), "jwks_uri": format!("{at}/keys"), "token_endpoint_auth_methods_supported": ["client_secret_post"]})) } }),
            get("/keys", async || { Json(json!({"keys": [{"kty": "EC", "crv": "P-256", "alg": "ES256", "use": "sig", "kid": "one", "x": KEY_X, "y": KEY_Y}]})) }),
            post("/token", move |Form(form): Form<HashMap<String, String>>| { let me = me.clone(); async move { me.asked.lock().unwrap().push(form); Json(json!({"access_token": "x", "id_token": signed(&me.says.lock().unwrap(), "one")})) } }),
        ] });
        tokio::spawn(async move { app.serve(door).await.unwrap() });
        idp
    }
    /// What it will say about someone, answering a request with this nonce.
    pub fn say(&self, subject: &str, email: &str, verified: bool, nonce: &str) -> Value {
        let now = chrono::Utc::now().timestamp();
        let claims = json!({"iss": self.address, "aud": "our-id", "sub": subject, "email": email, "email_verified": verified, "name": "Ada", "nonce": nonce, "iat": now, "exp": now + 300});
        *self.says.lock().unwrap() = claims.clone();
        claims
    }
}
pub fn b64(bytes: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(bytes)
}
