//! Checking code and trying a function, before or after it is deployed.

use crate::engine::Json;
use ax1s_db::{Record, sql};
use ax1s_http::{Body, Request, Status, post};
use std::collections::BTreeMap;
use std::sync::Arc;

use crate::engine::{Admin, App, Caller, Ctx, Error, Result};
use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::functions::deploy::{Files, build_refused};
use crate::functions::execution::Given;
use crate::functions::execution::run;
use crate::functions::state::{missing, of};

/// The largest body a try can send.
const LARGEST_TRY: usize = 6 << 20;

/// The code to check.
#[derive(Deserialize)]
pub struct Source {
    pub source: String,
    #[serde(default)]
    pub files: Files,
}
/// What to call the function with.
#[derive(Deserialize)]
pub struct Try {
    /// Code to run in place of what is deployed.
    pub source: Option<String>,
    /// The other files to run it with. Left out: the deployed ones.
    pub files: Option<Files>,
    #[serde(default = "plain_method")]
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
pub fn plain_method() -> String {
    "POST".into()
}
/// `POST …/functions/check`: builds code without keeping it, and says what is wrong with it.
#[post("/functions/v1/manage/functions/check")]
pub async fn check(app: Arc<App>, _: Admin, Json(asked): Json<Source>) -> Result<Json<Value>> {
    Ok(Json(
        match of(&app)?
            .builder
            .build(&asked.source, &asked.files, &BTreeMap::new(), &BTreeMap::new())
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
#[post("/functions/v1/manage/functions/{name}/try")]
pub async fn attempt(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    Json(asked): Json<Try>,
) -> Result<Json<Value>> {
    let functions = of(&app)?;
    let function = functions.find(&app, &name).await?;
    if !["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
        .contains(&asked.method.as_str())
    {
        return Err(Error::invalid("That is not a method."));
    }
    let code = if asked.source.is_some() || asked.files.is_some() {
        let row = app.db
            .maybe::<Record>(sql!("SELECT packages, lock, source, files FROM fn.versions WHERE function = {name} AND version = {function.version}"))
            .await?
            .ok_or_else(|| missing(&name))?;
        let read = |i: usize| serde_json::from_value(row.get(i)).unwrap_or_default();
        let source = asked.source.clone().unwrap_or_else(|| row.get(2));
        let files = match &asked.files {
            Some(files) => files.clone(),
            None => serde_json::from_value(row.get(3)).map_err(Error::internal)?,
        };
        Some(
            functions
                .builder
                .build(&source, &files, &read(0), &read(1))
                .await
                .map_err(build_refused)?
                .code,
        )
    } else {
        None
    };
    let caller = match asked.as_user.as_deref().filter(|id| !id.is_empty()) {
        Some(id) => Some(find_caller(&app, &ctx, id).await?),
        None => None,
    };
    let mut headers: Vec<(String, String)> =
        asked.headers.into_iter().map(|(name, value)| (name.to_lowercase(), value)).collect();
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
    if !id.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_')) {
        return Err(nobody());
    }
    let router = app
        .router
        .get()
        .cloned()
        .ok_or_else(|| Error::unavailable("The project is still starting."))?;
    let path = format!("/auth/v1/manage/users/{id}");
    let mut request = ::http::Request::get(&path).body(Body::empty()).map_err(Error::internal)?;
    request.extensions_mut().insert(Ctx { method: "GET".into(), path, ..ctx.clone() });
    let answer = router.send(request).await;
    if answer.status() != Status::OK {
        return Err(nobody());
    }
    let found: Value = serde_json::from_slice(&answer.into_body().bytes(1 << 20).await?)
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
