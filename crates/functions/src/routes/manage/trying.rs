//! Checking code and trying a function, before or after it is deployed.

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::Json;
use axum::body::{Body, to_bytes};
use axum::extract::{Path, Request, State};
use axum::http::StatusCode;
use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use kernel::{Admin, App, Caller, Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use tower::ServiceExt;

use crate::deploy::build_refused;
use crate::execution::Given;
use crate::execution::run;
use crate::state::{missing, of};

/// The largest body a try can send.
const LARGEST_TRY: usize = 6 << 20;

/// The code to check.
#[derive(Deserialize)]
pub struct Source {
    pub source: String,
}
/// What to call the function with.
#[derive(Deserialize)]
pub struct Try {
    /// Code to run in place of what is deployed.
    pub source: Option<String>,
    #[serde(default = "post")]
    pub method: String,
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub headers: BTreeMap<String, String>,
    #[serde(default)]
    pub body: Value,
    /// Someone's id: the function is called as if they had.
    pub as_user: Option<String>,
}
pub fn post() -> String {
    "POST".into()
}
/// `POST …/functions/check`: builds code without keeping it, and says what is wrong with it.
pub async fn check(
    State(app): State<Arc<App>>,
    _: Admin,
    Json(asked): Json<Source>,
) -> Result<Json<Value>> {
    Ok(Json(
        match of(&app)?
            .builder
            .build(&asked.source, &BTreeMap::new(), &BTreeMap::new())
            .await
        {
            Ok(built) => json!({
                "ok": true,
                "errors": [],
                "packages": built
                    .packages
                    .iter()
                    .map(|(name, version)| format!("{name}@{version}"))
                    .collect::<Vec<_>>(),
                "size": built.code.len()
            }),
            Err(problems) => json!({"ok": false, "errors": problems, "packages": [], "size": 0}),
        },
    ))
}

/// `POST …/functions/{name}/try`: runs it once. It is a real run: what it changes stays changed.
pub async fn attempt(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
    Json(asked): Json<Try>,
) -> Result<Json<Value>> {
    let functions = of(&app)?;
    let function = functions.find(&app, &name).await?;
    if !["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
        .contains(&asked.method.as_str())
    {
        return Err(Error::invalid("That is not a method."));
    }
    let code = match &asked.source {
        Some(source) => {
            let row = app
                .db()
                .await?
                .query_opt(
                    "SELECT packages, lock FROM fn.versions WHERE function = $1 AND version = $2",
                    &[&name, &function.version],
                )
                .await?
                .ok_or_else(|| missing(&name))?;
            let read = |i: usize| serde_json::from_value(row.get(i)).unwrap_or_default();
            Some(
                functions
                    .builder
                    .build(source, &read(0), &read(1))
                    .await
                    .map_err(build_refused)?
                    .code,
            )
        }
        None => None,
    };
    let caller = match asked.as_user.as_deref().filter(|id| !id.is_empty()) {
        Some(id) => Some(find_caller(&app, &ctx, id).await?),
        None => None,
    };
    let mut headers: Vec<(String, String)> = asked
        .headers
        .into_iter()
        .map(|(name, value)| (name.to_lowercase(), value))
        .collect();
    let body = match asked.body {
        Value::Null => Vec::new(),
        Value::String(text) => text.into_bytes(),
        data => data.to_string().into_bytes(),
    };
    if body.len() > LARGEST_TRY {
        return Err(Error::invalid("A function takes at most 6 MB.").code("too_large"));
    }
    if !body.is_empty() && !headers.iter().any(|(name, _)| name == "content-type") {
        headers.push(("content-type".into(), "application/json".into()));
    }
    let (path, query) = match asked.path.split_once('?') {
        Some((path, query)) => (path, Some(query.to_owned())),
        None => (asked.path.as_str(), None),
    };
    let path = if path.trim_matches('/').is_empty() {
        String::new()
    } else {
        format!("/{}", path.trim_start_matches('/'))
    };
    let given = Given {
        method: asked.method,
        headers,
        body: body.into(),
        path,
        query,
        caller,
        ip: ctx.ip.clone(),
        agent: ctx.agent.clone(),
        trigger: json!({"kind": "call"}),
        event: None,
        depth: 0,
        patient: true,
    };
    let answer = run(&app, &functions, &function, code.as_deref(), given).await?;
    let headers: Map<String, Value> = answer
        .headers
        .iter()
        .map(|(name, value)| (name.clone(), String::from_utf8_lossy(value).into()))
        .collect();
    let (body, encoded) = match std::str::from_utf8(&answer.body) {
        Ok(text) => (text.to_owned(), false),
        Err(_) => (B64.encode(&answer.body), true),
    };
    Ok(Json(json!({
        "status": answer.status,
        "headers": headers,
        "body": body,
        "base64": encoded,
        "logs": answer.logs,
        "error": answer.error,
        "ms": answer.ms
    })))
}

/// Someone as their token would have them. `auth` knows; it is asked at its own address, inside.
async fn find_caller(app: &Arc<App>, ctx: &Ctx, id: &str) -> Result<Caller> {
    let nobody = || Error::not_found("There is no such user.").code("no_user");
    if !id
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'))
    {
        return Err(nobody());
    }
    let router = app
        .router
        .get()
        .cloned()
        .ok_or_else(|| Error::unavailable("The project is still starting."))?;
    let path = format!("/auth/v1/manage/users/{id}");
    let mut request = Request::get(&path)
        .body(Body::empty())
        .map_err(Error::internal)?;
    request.extensions_mut().insert(Ctx {
        method: "GET".into(),
        path,
        ..ctx.clone()
    });
    let answer = router
        .oneshot(request)
        .await
        .unwrap_or_else(|never| match never {});
    if answer.status() != StatusCode::OK {
        return Err(nobody());
    }
    let found: Value = serde_json::from_slice(
        &to_bytes(answer.into_body(), 1 << 20)
            .await
            .map_err(Error::internal)?,
    )
    .map_err(Error::internal)?;
    let list = |name: &str| serde_json::from_value(found[name].clone()).unwrap_or_default();
    Ok(Caller {
        kind: "user".into(),
        id: found["id"].as_str().unwrap_or(id).into(),
        email: found["email"].as_str().map(Into::into),
        roles: list("roles"),
        permissions: list("permissions"),
        aal: "aal1".into(),
        ..Default::default()
    })
}
