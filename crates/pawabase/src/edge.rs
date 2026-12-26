//! What every request passes on its way in and every answer on its way out.

use std::{sync::Arc, time::{Duration, Instant}};
use anyhow::Result;
use arc_swap::ArcSwap;
use axum::{Router, extract::{DefaultBodyLimit, Request, State}, http::{HeaderName, HeaderValue, header}, middleware::{Next, from_fn_with_state}, response::Response};
use kernel::{App, Ctx, Error, error::Said};
use tower_http::{compression::{CompressionLayer, Predicate, predicate::{DefaultPredicate, SizeAbove}}, cors::{AllowOrigin, CorsLayer, ExposeHeaders}};
use crate::log::{Line, Log};

const REQUEST: HeaderName = HeaderName::from_static("x-request-id");
/// A page someone else wrote gets an origin of its own: on ours it could read Studio's token.
const APART: HeaderValue = HeaderValue::from_static("sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads");

/// The project's own settings, changed in Studio.
#[derive(Clone, Debug, Default, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Project { pub name: String, pub allowed_origins: Vec<String> }
pub struct Origins(ArcSwap<Vec<String>>);
impl Origins {
    pub async fn read(&self, app: &App) -> kernel::Result<()> {
        let mut all = project(app).await?.allowed_origins;
        all.extend(app.settings.allowed_origins.iter().cloned());
        self.0.store(Arc::new(all));
        Ok(())
    }
    /// With none written down every website may ask: keys and policies decide what it gets, and nothing here goes by cookies.
    fn allow(&self, origin: &str, own: &str) -> bool { let all = self.0.load(); all.is_empty() || origin == own || all.iter().any(|o| o == "*" || o.trim_end_matches('/') == origin) }
}
pub async fn project(app: &App) -> kernel::Result<Project> { Ok(app.setting("project").await?.and_then(|v| serde_json::from_value(v).ok()).unwrap_or_default()) }

pub async fn around(app: &Arc<App>, log: &Arc<Log>, router: Router) -> Result<Router> {
    let origins = Arc::new(Origins(ArcSwap::default()));
    origins.read(app).await?;
    app.share(origins.clone());
    let mut news = app.news.subscribe();
    tokio::spawn({ let (app, origins) = (app.clone(), origins.clone()); async move {
        use tokio::sync::broadcast::error::RecvError;
        loop { match news.recv().await { Ok(word) if word.is_empty() || word == "project" => { let _ = origins.read(&app).await; } Err(RecvError::Closed) => return, _ => {} } }
    } });
    let own = app.settings.public_url.clone();
    let cors = CorsLayer::new().allow_origin(AllowOrigin::predicate(move |origin, _| origin.to_str().is_ok_and(|o| origins.allow(o, &own))))
        .allow_methods(tower_http::cors::AllowMethods::mirror_request()).allow_headers(tower_http::cors::AllowHeaders::mirror_request()).expose_headers(ExposeHeaders::any()).max_age(Duration::from_secs(86_400));
    let compress = CompressionLayer::new().gzip(true).quality(tower_http::CompressionLevel::Fastest).compress_when(SizeAbove::new(1024).and(DefaultPredicate::new()).and(|_: http::StatusCode, _: http::Version, _: &http::HeaderMap, about: &http::Extensions| {
        // a file is sent as it is, or in the part that was asked for
        about.get::<Ctx>().is_none_or(|c| !c.path.starts_with("/storage/"))
    }));
    // the last one here is the first to see a request
    Ok(router.layer(DefaultBodyLimit::max(app.settings.max_body)).layer(compress).layer(cors).layer(from_fn_with_state(log.clone(), watch)))
}
pub async fn nothing() -> Error { Error::not_found("There is nothing at this address.") }

async fn watch(State(log): State<Arc<Log>>, request: Request, next: Next) -> Response {
    let began = Instant::now();
    let id = kernel::id();
    let (method, path) = (request.method().to_string(), request.uri().path().chars().take(500).collect::<String>());
    let agent = request.headers().get(header::USER_AGENT).and_then(|v| v.to_str().ok()).map(|a| a.chars().take(300).collect());
    let mut response = next.run(request).await;
    let headers = response.headers_mut();
    if let Ok(id) = HeaderValue::from_str(&id) { headers.insert(REQUEST, id); }
    headers.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    let studio = path == "/" || path.starts_with("/studio");
    if !studio {
        let kind = headers.get(header::CONTENT_TYPE).and_then(|v| v.to_str().ok()).unwrap_or_default().to_ascii_lowercase();
        // sign-in's own pages have stricter rules, and the button on one must come from our origin
        if !path.starts_with("/auth/") && ["html", "svg", "xml"].iter().any(|k| kind.contains(k)) { headers.append(header::CONTENT_SECURITY_POLICY, APART); }
        let ctx = response.extensions().get::<Ctx>();
        log.write(Line { at: chrono::Utc::now(), id, service: service(&path), method, status: response.status().as_u16(), ms: began.elapsed().as_millis().min(i32::MAX as u128) as i32, agent,
            ip: ctx.map(|c| c.ip.clone()).unwrap_or_default(), actor: ctx.and_then(|c| c.actor()).map(str::to_owned), error: response.extensions().get::<Said>().map(|s| format!("{}: {}", s.code, s.message)), path });
    }
    response
}
fn service(path: &str) -> &'static str {
    match path.split('/').nth(1).unwrap_or_default() { "rest" => "data", "auth" => "auth", "functions" => "functions", "webhooks" => "webhooks", "realtime" => "realtime", "storage" => "files", "control" => "project", _ => "other" }
}
