#![allow(dead_code)]
use axum::{
    Json, Router,
    extract::{Path, RawQuery, State},
    middleware::from_fn_with_state,
    routing::get,
};
use futures::{SinkExt, StreamExt};
use kernel::{
    App, Caller, Ctx,
    access::identify,
    app::Changed,
    keys::issue,
    testing::{self, Client, PUBLISHABLE, SECRET},
};
use pawabase_realtime::{Limits, MIGRATIONS, install_with};
use serde_json::{Value, json};
use std::{net::SocketAddr, sync::Arc, time::Duration};
use tokio::net::{TcpListener, TcpStream};
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream, connect_async, tungstenite::Message};

pub struct Server {
    pub app: Arc<App>,
    pub at: SocketAddr,
    pub http: Client,
}
/// Stands in for the data API: the rows whose owner is asking, and what was asked.
async fn rest(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path(table): Path<String>,
    RawQuery(query): RawQuery,
) -> kernel::Result<Json<Value>> {
    let owner = ctx.caller.as_ref().map(|c| c.id.clone());
    if owner.as_deref() == Some("barred") {
        return Err(kernel::Error::forbidden("Not you."));
    }
    let rows = app.db().await?.query(&format!("SELECT to_jsonb(t) - 'secret' FROM \"{table}\" t WHERE $1::text IS NULL OR owner_id = $1 ORDER BY id"), &[&owner]).await?;
    Ok(Json(
        json!({"data": rows.iter().map(|r| r.get::<_, Value>(0)).collect::<Vec<_>>(), "total": rows.len(), "asked": query}),
    ))
}
pub async fn server(name: &str, limits: Limits) -> Server {
    let app = testing::app(name, &[MIGRATIONS]).await;
    let routes = install_with(&app, limits)
        .await
        .unwrap()
        .route("/rest/v1/{table}", get(rest));
    let http = Client::new(&app, routes.clone(), SECRET);
    let router: Router = routes
        .layer(from_fn_with_state(app.clone(), identify))
        .with_state(app.clone());
    let _ = app.router.set(router.clone());
    app.work();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let at = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(
            listener,
            router.into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
        .unwrap()
    });
    Server { app, at, http }
}
pub fn quick() -> Limits {
    Limits {
        sweep: Duration::from_millis(100),
        debounce: Duration::from_millis(30),
        ..Limits::default()
    }
}
pub fn person(id: &str) -> Caller {
    Caller {
        kind: "user".into(),
        id: id.into(),
        session: format!("session-{id}"),
        ..Default::default()
    }
}

impl Server {
    pub fn token(&self, id: &str, seconds: i64) -> String {
        self.app.keys().sign(&issue(&person(id), "test", seconds))
    }
    pub async fn rule(&self, pattern: &str, rule: Value) {
        let answer = self
            .http
            .ask(
                "PUT",
                &format!("/realtime/v1/manage/channels/{pattern}"),
                rule,
            )
            .await;
        assert_eq!(answer.status, 200, "{}", answer.json());
    }
    /// A table whose rows belong to someone, with a hidden field, and whose changes are events.
    pub async fn notes(&self) {
        let settings =
            json!({"events": true, "operations": {"list": "owner"}, "hidden": ["secret"]});
        let client = self.app.db().await.unwrap();
        client.batch_execute("CREATE TABLE notes (id bigint PRIMARY KEY, owner_id text, body text, secret text);
            CREATE TRIGGER told AFTER INSERT OR UPDATE OR DELETE ON notes FOR EACH ROW EXECUTE FUNCTION pb.capture()").await.unwrap();
        client
            .execute(
                "INSERT INTO pb.tables (name, settings) VALUES ('notes', $1)",
                &[&settings],
            )
            .await
            .unwrap();
        self.app.changed(Changed::Catalog).await.unwrap();
    }
    pub async fn sql(&self, sql: &str) {
        self.app
            .db()
            .await
            .unwrap()
            .batch_execute(sql)
            .await
            .unwrap();
        self.app.events.wake();
    }
    pub async fn socket(&self, key: &str, token: Option<&str>) -> Socket {
        let token = token.map(|t| format!("&token={t}")).unwrap_or_default();
        let (line, _) = connect_async(format!(
            "ws://{}/realtime/v1/socket?apikey={key}{token}",
            self.at
        ))
        .await
        .unwrap();
        Socket { line, refs: 0 }
    }
    /// Connected and welcomed.
    pub async fn open(&self, id: Option<&str>) -> Socket {
        let token = id.map(|id| self.token(id, 600));
        let mut socket = self.socket(PUBLISHABLE, token.as_deref()).await;
        let welcome = socket.next().await;
        assert_eq!(
            (&welcome["type"], &welcome["user_id"]),
            (&json!("welcome"), &json!(id))
        );
        socket
    }
    pub async fn server_socket(&self) -> Socket {
        let mut socket = self.socket(SECRET, None).await;
        socket.next().await;
        socket
    }
}
pub struct Socket {
    pub line: WebSocketStream<MaybeTlsStream<TcpStream>>,
    refs: u32,
}
impl Socket {
    pub async fn send(&mut self, frame: Value) {
        self.line
            .send(Message::text(frame.to_string()))
            .await
            .unwrap();
    }
    async fn message(&mut self) -> Message {
        loop {
            match tokio::time::timeout(Duration::from_secs(5), self.line.next())
                .await
                .expect("something to arrive")
                .expect("an open socket")
                .unwrap()
            {
                Message::Ping(_) | Message::Pong(_) => {}
                message => return message,
            }
        }
    }
    pub async fn next(&mut self) -> Value {
        match self.message().await {
            Message::Text(text) => serde_json::from_str(&text).unwrap(),
            other => panic!("expected a frame, got {other:?}"),
        }
    }
    pub async fn until(&mut self, kind: &str) -> Value {
        loop {
            let frame = self.next().await;
            if frame["type"] == kind {
                return frame;
            }
        }
    }
    /// The code it is closed with.
    pub async fn code(&mut self) -> u16 {
        loop {
            if let Message::Close(frame) = self.message().await {
                return frame.expect("a reason").code.into();
            }
        }
    }
    pub async fn quiet(&mut self) {
        if let Ok(got) = tokio::time::timeout(Duration::from_millis(300), self.line.next()).await {
            panic!("nothing should arrive, got {got:?}");
        }
    }
    pub async fn ask(&mut self, mut frame: Value) -> Value {
        self.refs += 1;
        let to = self.refs.to_string();
        frame["ref"] = json!(to);
        self.send(frame).await;
        loop {
            let frame = self.next().await;
            if frame["ref"] == json!(to) {
                return frame;
            }
        }
    }
    pub async fn join(&mut self, channel: &str) -> Value {
        self.ask(json!({"type": "subscribe", "channel": channel}))
            .await
    }
}
