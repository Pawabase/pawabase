//! A project with only this part in it, and stand-ins for the parts functions call.

use ax1s_http::{Axis, HeaderMap, IntoResponse, Request, Response, Status, any, get, options};
use pawabase::engine::{
    App, Caller, Ctx, Json,
    db::Migrations,
    keys::issue,
    testing::{self, Client, PUBLISHABLE, SECRET, around},
};
use pawabase::functions::{MIGRATIONS, Setup, install_with};
use serde_json::{Value, json};
use std::{
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::OnceCell;

pub struct World {
    pub app: Arc<App>,
    pub admin: Client,
    pub anyone: Client,
}

/// Answers with who it was asked as.
#[any("/rest/v1/{*path}")]
async fn echo(ctx: Ctx, request: Request) -> Json<Value> {
    let headers: Vec<String> = request.headers().keys().map(ToString::to_string).collect();
    Json(
        json!({"data": [{"path": request.uri().to_string(), "credential": format!("{:?}", ctx.credential), "caller": ctx.caller.map(|c| c.id), "depth": ctx.depth, "headers": headers}], "page": 1, "per_page": 50, "total": 1}),
    )
}
#[get("/auth/v1/manage/users/{id}")]
async fn user(_: pawabase::engine::Admin, id: String) -> Response {
    if id == "u1" {
        Json(json!({"id": "u1", "email": "ada@example.com", "roles": ["editor"]})).into_response()
    } else {
        Status::NOT_FOUND.into_response()
    }
}

/// Machine code of the runner, made once for all tests and linked into each one's data folder.
async fn runner(app: &App) {
    static MADE: OnceCell<()> = OnceCell::const_new();
    let shared = PathBuf::from(concat!(env!("CARGO_TARGET_TMPDIR"), "/data"));
    MADE.get_or_init(|| async {
        let settings = pawabase::engine::settings::Settings {
            data: shared.clone(),
            ..testing::settings("none")
        };
        pawabase::functions::process::prepare(&settings).await.unwrap();
    })
    .await;
    std::fs::create_dir_all(&app.settings.data).unwrap();
    std::os::unix::fs::symlink(shared.join("runner"), app.settings.data.join("runner")).unwrap();
    std::fs::create_dir_all(shared.join("packages")).unwrap();
    std::os::unix::fs::symlink(shared.join("packages"), app.settings.data.join("packages"))
        .unwrap();
}
pub fn setup() -> Setup {
    Setup { program: env!("CARGO_BIN_EXE_pawabase").into(), ..Setup::new().unwrap() }
}

impl World {
    pub async fn new(name: &str) -> Self {
        Self::with(name, setup()).await
    }
    pub async fn with(name: &str, setup: Setup) -> Self {
        let _ = tracing_subscriber::fmt()
            .with_env_filter(std::env::var("RUST_LOG").unwrap_or_else(|_| "off".into()))
            .try_init();
        let parts: &[Migrations] = &[MIGRATIONS];
        Self::over(testing::app(&format!("fn_{name}"), parts).await, setup).await
    }
    /// Another server of the same project.
    pub async fn beside(&self) -> Self {
        let settings = pawabase::engine::settings::Settings {
            data: std::env::temp_dir().join(format!("pawabase-beside-{}", pawabase::engine::id())),
            ..self.app.settings.clone()
        };
        Self::over(App::open(settings, &[MIGRATIONS]).await.unwrap(), setup()).await
    }
    async fn over(app: Arc<App>, setup: Setup) -> Self {
        runner(&app).await;
        let part = install_with(&app, setup).await.unwrap();
        let router = options! { with: [part], routes: [echo, user] };
        let inside = Axis::new(around(&app, router.clone())).ready().unwrap();
        let _ = app.router.set(inside);
        app.work();
        Self {
            admin: Client::new(&app, router.clone(), SECRET),
            anyone: Client::new(&app, router, PUBLISHABLE),
            app,
        }
    }
    /// Someone signed in, with these roles.
    pub fn person(&self, id: &str, roles: &[&str]) -> Client {
        let caller = Caller {
            kind: "user".into(),
            id: id.into(),
            email: Some(format!("{id}@example.com")),
            roles: roles.iter().map(|r| (*r).into()).collect(),
            aal: "aal1".into(),
            session: "s".into(),
            ..Default::default()
        };
        let token = self.app.keys().sign(&issue(&caller, &self.app.settings.public_url, 600));
        self.anyone.with(PUBLISHABLE, Some(&token))
    }
    pub async fn function(&self, name: &str, source: &str, more: Value) -> Value {
        let mut body = json!({"name": name, "source": source, "access": "key"});
        body.as_object_mut().unwrap().extend(more.as_object().cloned().unwrap_or_default());
        let made = self.admin.post("/functions/v1/manage/functions", body).await;
        assert_eq!(made.status, 201, "{}", made.json());
        made.json()
    }
    pub async fn call(&self, name: &str, body: Value) -> (u16, Value) {
        let answer = self.admin.post(&format!("/functions/v1/{name}"), body).await;
        (answer.status.as_u16(), answer.json())
    }
    pub async fn sql(&self, sql: &str) {
        self.app.db().await.unwrap().batch_execute(sql).await.unwrap();
    }
    pub async fn number(&self, sql: &str) -> i64 {
        self.app.db().await.unwrap().query_one(sql, &[]).await.unwrap().get(0)
    }
    /// Asks until the answer is as it should be.
    pub async fn until(&self, path: &str, seconds: u64, yes: impl Fn(&Value) -> bool) -> Value {
        let started = Instant::now();
        loop {
            let now = self.admin.get(path).await.json();
            if yes(&now) {
                return now;
            }
            assert!(
                started.elapsed() < Duration::from_secs(seconds),
                "{path} never became as it should: {now}"
            );
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }
}
/// A server that writes down what it is sent and answers what `answer` says.
pub struct Receiver {
    pub url: String,
    pub got: Arc<std::sync::Mutex<Vec<(HeaderMap, String)>>>,
}
impl Receiver {
    pub async fn new(answer: impl Fn(usize) -> u16 + Clone + Send + Sync + 'static) -> Self {
        let got: Arc<std::sync::Mutex<Vec<_>>> = Arc::default();
        let kept = got.clone();
        let fallback = move |headers: HeaderMap, body: String| {
            let (kept, answer) = (kept.clone(), answer.clone());
            async move {
                let mut kept = kept.lock().unwrap();
                kept.push((headers, body));
                Status::from_u16(answer(kept.len())).unwrap()
            }
        };
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/hook", listener.local_addr().unwrap());
        tokio::spawn(Axis::new(options! { fallback: fallback }).serve(listener));
        Self { url, got }
    }
}
/// The functions process Core has now.
pub async fn process_of(world: &World) -> Option<i32> {
    world.admin.get("/functions/v1/manage/stats").await.json()["process"]["pid"]
        .as_i64()
        .map(|p| p as i32)
}
pub fn alive(pid: i32) -> bool {
    Path::new("/bin/kill").exists()
        && std::process::Command::new("/bin/kill")
            .args(["-0", &pid.to_string()])
            .stderr(std::process::Stdio::null())
            .status()
            .unwrap()
            .success()
}
pub fn kill(pid: i32) {
    assert!(
        std::process::Command::new("/bin/kill")
            .args(["-9", &pid.to_string()])
            .status()
            .unwrap()
            .success()
    );
}
