//! Running a function once, whoever or whatever asked for it.

use std::{sync::Arc, time::{Duration, Instant}};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use bytes::Bytes;
use http::StatusCode;
use kernel::{App, Caller, Error, Result};
use serde_json::{Value, json};
use crate::{runtime, state::{Call, Function, Functions}, wire};

/// What a function is given.
pub struct Given {
    pub method: String, pub headers: Vec<(String, String)>, pub body: Bytes,
    /// What comes after the function's name: `/42`, with its query.
    pub path: String, pub query: Option<String>,
    pub caller: Option<Caller>, pub ip: String, pub agent: Option<String>,
    pub trigger: Value, pub event: Option<Value>, pub depth: i32,
    /// Nobody waits: a process that has to start first is waited for.
    pub patient: bool,
}
impl Given {
    pub fn json(body: &Value, trigger: Value) -> Self {
        Self { method: "POST".into(), headers: vec![("content-type".into(), "application/json".into())], body: body.to_string().into(), path: String::new(), query: None, caller: None, ip: String::new(), agent: None, trigger, event: None, depth: 0, patient: false }
    }
}
pub struct Answer { pub status: u16, pub headers: Vec<(String, Vec<u8>)>, pub body: Bytes, pub logs: Value, pub error: Option<String>, pub ms: i32,
    /// Trying again may help: it threw, ran out of time or was ended.
    pub again: bool }
impl Answer {
    fn refused(status: StatusCode, code: &str, message: &str, why: Option<String>, ms: i32) -> Self {
        let body = json!({"error": code, "message": message}).to_string().into();
        let why = why.map_or_else(|| message.to_owned(), |why| format!("{message} ({why})"));
        Self { status: status.as_u16(), headers: vec![("content-type".into(), b"application/json".to_vec())], body, logs: json!([{"level": "error", "message": why}]), error: Some(why), ms, again: true }
    }
    pub fn text(&self) -> String { String::from_utf8_lossy(&self.body).into_owned() }
    /// The answer as data: JSON when it is that, or its text.
    pub fn data(&self) -> Value { if self.body.is_empty() { Value::Null } else { serde_json::from_slice(&self.body).unwrap_or_else(|_| self.text().into()) } }
}

/// Runs a function. `code` in place of what is deployed, for trying it.
pub async fn run(app: &Arc<App>, functions: &Functions, function: &Function, code: Option<&str>, given: Given) -> Result<Answer> {
    let env = functions.env(app).await?;
    let call = functions.open(Call { function: function.name.clone(), caller: given.caller.clone(), admin: function.admin, sql: function.sql, depth: given.depth, ip: given.ip, agent: given.agent });
    let user = given.caller.as_ref().map(|c| json!({
        "id": c.id, "kind": c.kind, "email": c.email, "roles": c.roles, "permissions": c.permissions, "claims": c.claims,
        "org": c.org.as_ref().map(|o| &o.id), "orgRole": c.org.as_ref().map(|o| &o.role), "orgPermissions": c.org.as_ref().map(|o| &o.permissions),
    }));
    let query = given.query.map(|q| format!("?{q}")).unwrap_or_default();
    let head = json!({
        "env": &*env, "user": user, "method": given.method, "url": format!("{}/functions/v1/{}{}{query}", app.settings.public_url, function.name, given.path),
        "path": if given.path.is_empty() { "/" } else { &given.path }, "headers": given.headers, "event": given.event, "trigger": given.trigger,
        "bridge": {"url": format!("http://{}", sandbox::INTERNAL), "word": call.word},
    });
    let body: &[u8] = if matches!(given.method.as_str(), "GET" | "HEAD") { &[] } else { &given.body };
    let packed = sandbox::pack(&head, code.unwrap_or(&function.code), body);
    let time = function.timeout.min(app.settings.functions.time);
    let started = Instant::now();
    let reply = functions.runtime.run(packed, time, Duration::from_secs(if given.patient { 200 } else { 15 })).await;
    let ms = started.elapsed().as_millis() as i32;
    drop(call);
    let answer = match reply {
        Ok(reply) => {
            let read = |name: &str| reply.headers.get(name).and_then(|v| B64.decode(v.as_bytes()).ok()).and_then(|raw| serde_json::from_slice::<Vec<(String, String)>>(&raw).ok());
            let logs = read(wire::LOGS).unwrap_or_default();
            let threw = reply.headers.contains_key(wire::FAILED);
            let last = logs.iter().rev().find(|(level, _)| level == "error").map(|(_, text)| text.clone());
            let error = if threw { Some(last.unwrap_or_else(|| "The function failed.".into())) } else if reply.status >= 500 { Some(last.unwrap_or_else(|| format!("It answered {}.", reply.status))) } else { None };
            Answer {
                status: reply.status, body: reply.body, ms, again: threw || reply.status >= 500, error,
                headers: reply.headers.iter().filter(|(name, _)| !wire::is_hop(name.as_str()) && ![wire::LOGS, wire::FAILED, wire::ENDED].contains(&name.as_str())).map(|(name, value)| (name.to_string(), value.as_bytes().to_vec())).collect(),
                logs: logs.into_iter().map(|(level, message)| json!({"level": level, "message": message})).collect(),
            }
        }
        Err(runtime::Failure::Time) => Answer::refused(StatusCode::GATEWAY_TIMEOUT, "function_timeout", &format!("The function took longer than {} seconds.", time.as_secs()), None, ms),
        Err(runtime::Failure::Busy) => Answer::refused(StatusCode::SERVICE_UNAVAILABLE, "function_busy", "Too many functions are running. Try again in a moment.", None, ms),
        Err(runtime::Failure::NotStarted) => Answer::refused(StatusCode::SERVICE_UNAVAILABLE, "function_not_ready", "Functions are starting. Try again in a moment.", None, ms),
        Err(runtime::Failure::TooLarge) => Answer::refused(StatusCode::BAD_GATEWAY, "function_answer_too_large", "The function's answer is larger than 8 MB.", None, ms),
        Err(runtime::Failure::Crashed(why)) => {
            tracing::debug!(function = function.name, why, "a sandbox was ended");
            Answer::refused(StatusCode::BAD_GATEWAY, "function_crashed", &format!("The function was ended before it answered. Most often it needed more than {} MB of memory.", app.settings.functions.memory >> 20), None, ms)
        }
    };
    kernel::trace::span("function", &function.name, started, answer.error.is_none());
    for one in answer.logs.as_array().into_iter().flatten() {
        let level = match one["level"].as_str() { Some("error") => "error", Some("warn" | "warning") => "warning", _ => "info" };
        kernel::trace::say(kernel::trace::Line { user: given.caller.as_ref().map(|c| c.id.clone()), fields: json!({"function": function.name}), ..kernel::trace::line("functions", level, one["message"].as_str().unwrap_or_default()) });
    }
    Ok(answer)
}

/// Lets another part ask a function something, such as whether someone may sign up. What the function returns comes back; when it refuses (a status of 400
/// or more), its message is the error. It has two seconds, from when there is a process to run it in: after a quiet while one has to start first.
pub fn asker(app: &Arc<App>) -> impl Fn(String, Value) -> futures::future::BoxFuture<'static, Result<Value>> + Clone + Send + Sync + 'static {
    const TIME: Duration = Duration::from_secs(2);
    const START: Duration = Duration::from_secs(10);
    let app = app.clone();
    move |name, payload| {
        let app = app.clone();
        Box::pin(async move {
            let functions = crate::state::of(&app)?;
            let function = functions.find(&app, &name).await?;
            if !functions.runtime.ready(START).await { return Err(Error::unavailable("Functions are starting. Try again in a moment.").code("hook_failed")); }
            let answer = tokio::time::timeout(TIME, run(&app, &functions, &function, None, Given::json(&payload, json!({"kind": "hook"})))).await
                .map_err(|_| Error::unavailable(format!("The function \"{name}\" did not answer in time.")).code("hook_failed"))??;
            functions.history.add(&function, "POST", "/", Some("hook"), &answer);
            if answer.again { return Err(Error::unavailable(format!("The function \"{name}\" failed.")).code("hook_failed")); }
            if answer.status < 400 { return Ok(answer.data()); }
            let said = answer.data();
            Err(Error::forbidden(said["message"].as_str().or(said.as_str()).unwrap_or("This is not allowed.")).code("refused"))
        })
    }
}
