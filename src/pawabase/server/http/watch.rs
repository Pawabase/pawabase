//! Follows every request from its arrival to its answer, and hands it to the request log.
//!
//! It also gives each request an id (`x-request-id`), so a failure someone reports can be found in
//! the log, and puts pages that other people wrote apart from ours.

use std::{sync::Arc, time::Instant};

use ax1s_http::{Failed, HeaderMap, HeaderName, HeaderValue, Next, Request, Response, header};
use hyper::body::Body as _;

use crate::engine::{App, Credential, Ctx, allowance::Meter, trace::Here};

use super::{counted::Counted, pages};
use crate::control::request_log::{Line, Log};

const REQUEST_ID: HeaderName = HeaderName::from_static("x-request-id");
/// A page someone else wrote (a file, a function's answer) gets an origin of its own. On ours, its
/// script could read Studio's token.
const APART: HeaderValue = HeaderValue::from_static(
    "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads",
);
/// Kinds of answer a browser runs scripts in.
const PAGE_KINDS: [&str; 3] = ["html", "svg", "xml"];

const LONGEST_PATH: usize = 500;
const LONGEST_AGENT: usize = 300;

/// What the request said about itself, read before the request is passed on.
struct Asker {
    agent: Option<String>,
    country: Option<String>,
    bytes_in: i64,
}

impl Asker {
    fn read(headers: &HeaderMap) -> Self {
        let word = |name: &str| headers.get(name).and_then(|value| value.to_str().ok());
        Self {
            agent: word("user-agent").map(|agent| agent.chars().take(LONGEST_AGENT).collect()),
            // Only a proxy that knows says so. Anyone can send this header, so it is shown in
            // Studio and never used to decide anything.
            country: word("cf-ipcountry")
                .filter(|country| {
                    country.len() == 2 && country.bytes().all(|byte| byte.is_ascii_alphanumeric())
                })
                .map(str::to_ascii_uppercase),
            bytes_in: word("content-length").and_then(|length| length.parse().ok()).unwrap_or(0),
        }
    }
}

/// The middleware around every request.
///
/// Not everything is written down. Studio's own files and questions, and the health check, are no
/// traffic of the project's: counting them would make a quiet project look busy.
pub async fn watch(app: Arc<App>, log: Arc<Log>, request: Request, next: Next) -> Response {
    let began = Instant::now();
    let id = crate::engine::id();
    let method = request.method().to_string();
    let path: String = request.uri().path().chars().take(LONGEST_PATH).collect();
    let asker = Asker::read(request.headers());

    // Everything the parts do while they answer is gathered under this request.
    let here = Here::new(&id);
    let mut response = here.clone().within(next.run(request)).await;

    let is_page = response.extensions().get::<pages::Page>().is_some();
    let headers = response.headers_mut();
    if let Ok(id) = HeaderValue::from_str(&id) {
        headers.insert(REQUEST_ID, id);
    }
    headers.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    if pages::own(&path) || is_page {
        return response;
    }
    keep_apart(&path, headers);
    let bytes_out = size_of(&response);

    let ctx = response.extensions().get::<Ctx>();
    let by_studio = ctx.is_some_and(|ctx| matches!(ctx.credential, Credential::Studio { .. }));
    if by_studio || matches!(path.as_str(), "/healthz" | "/health") {
        return response;
    }

    app.allowance.add(Meter::Requests, 1);
    let caller = ctx.and_then(|ctx| ctx.caller.as_ref());
    let role = if caller.is_some() {
        "authenticated"
    } else if ctx.is_some_and(|ctx| ctx.is_service()) {
        "service_role"
    } else {
        "anon"
    };
    log.write(Line {
        at: chrono::Utc::now(),
        id,
        service: service(&path),
        method,
        status: response.status().as_u16(),
        us: began.elapsed().as_micros().min(i32::MAX as u128) as i32,
        ip: ctx.map(|ctx| ctx.ip.clone()).unwrap_or_default(),
        actor: ctx.and_then(|ctx| ctx.actor()).map(str::to_owned),
        user: caller.map(|caller| caller.id.clone()),
        agent: asker.agent,
        error: response
            .extensions()
            .get::<Failed>()
            .map(|said| format!("{}: {}", said.code, said.message)),
        key: ctx.and_then(|ctx| match &ctx.credential {
            Credential::Publishable { id } | Credential::Secret { id } => Some(id.clone()),
            _ => None,
        }),
        role,
        country: asker.country,
        bytes_in: asker.bytes_in,
        bytes_out,
        spans: here.spans(),
        path,
    });
    let (head, body) = response.into_parts();
    Response::from_parts(head, Counted::body(body, &app))
}

/// Gives pages from files and functions an origin of their own.
///
/// Sign-in's own pages are left out: they have stricter rules already, and the button on one must
/// come from our origin.
fn keep_apart(path: &str, headers: &mut HeaderMap) {
    let kind = headers
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .unwrap_or_default()
        .to_ascii_lowercase();
    if !path.starts_with("/auth/") && PAGE_KINDS.iter().any(|page| kind.contains(page)) {
        headers.append(header::CONTENT_SECURITY_POLICY, APART);
    }
}

/// How large the answer is, when that is known before it is sent. A stream counts as nothing.
fn size_of(response: &Response) -> i64 {
    response
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.parse().ok())
        .or_else(|| response.body().size_hint().exact().map(|size| size as i64))
        .unwrap_or(0)
}

/// Which part answers this address.
fn service(path: &str) -> &'static str {
    match path.split('/').nth(1).unwrap_or_default() {
        "rest" => "data",
        "auth" => "auth",
        "functions" => "functions",
        "webhooks" => "webhooks",
        "realtime" => "realtime",
        "storage" => "files",
        "mail" => "mail",
        "control" => "project",
        _ => "other",
    }
}
