//! Running a function once, whoever or whatever asked for it.

pub mod access;
pub mod answer;
pub mod given;
pub mod headers;
pub mod hooks;

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::{Duration, Instant};

use kernel::{App, Caller, Result};
use serde_json::{Value, json};

use crate::state::{Call, Function, Functions};

pub use answer::Answer;
pub use given::Given;
pub use hooks::asker;

/// How long a call waits for the functions process to start, when someone waits for the answer.
const PATIENCE: Duration = Duration::from_secs(15);

/// The same when nobody does.
const PATIENCE_ALONE: Duration = Duration::from_secs(200);

/// Runs a function. `code` in place of what is deployed, for trying it.
pub async fn run(
    app: &Arc<App>,
    functions: &Functions,
    function: &Function,
    code: Option<&str>,
    given: Given,
) -> Result<Answer> {
    let env = functions.env(app).await?;
    let call = functions.open(Call {
        function: function.name.clone(),
        caller: given.caller.clone(),
        admin: function.admin,
        sql: function.sql,
        depth: given.depth,
        ip: given.ip.clone(),
        agent: given.agent.clone(),
    });
    let head = head(app, function, &env, &call.word, &given);
    let body: &[u8] = if matches!(given.method.as_str(), "GET" | "HEAD") {
        &[]
    } else {
        &given.body
    };
    let packed = sandbox::pack(&head, code.unwrap_or(&function.code), body);
    let time = function.timeout.min(app.settings.functions.time);
    let started = Instant::now();
    let reply = functions
        .runtime
        .run(
            packed,
            time,
            if given.patient {
                PATIENCE_ALONE
            } else {
                PATIENCE
            },
        )
        .await;
    let ms = started.elapsed().as_millis() as i32;
    drop(call);
    let answer = match reply {
        Ok(reply) => Answer::read(reply, ms),
        Err(failure) => Answer::missing(app, function, failure, time, ms),
    };
    kernel::trace::span("function", &function.name, started, answer.error.is_none());
    log(function, given.caller.as_ref(), &answer);
    Ok(answer)
}

/// What goes before the code: who calls, with what, and the word that lets it ask for things.
fn head(
    app: &App,
    function: &Function,
    env: &BTreeMap<String, String>,
    word: &str,
    given: &Given,
) -> Value {
    let user = given.caller.as_ref().map(|c| {
        json!({
            "id": c.id,
            "kind": c.kind,
            "email": c.email,
            "roles": c.roles,
            "permissions": c.permissions,
            "claims": c.claims,
            "org": c.org.as_ref().map(|o| &o.id),
            "orgRole": c.org.as_ref().map(|o| &o.role),
            "orgPermissions": c.org.as_ref().map(|o| &o.permissions)
        })
    });
    let query = given
        .query
        .as_ref()
        .map(|q| format!("?{q}"))
        .unwrap_or_default();
    json!({
        "env": env,
        "user": user,
        "method": given.method,
        "url": format!(
            "{}/functions/v1/{}{}{query}",
            app.settings.public_url, function.name, given.path
        ),
        "path": if given.path.is_empty() { "/" } else { &given.path },
        "headers": given.headers,
        "event": given.event,
        "trigger": given.trigger,
        "bridge": {"url": format!("http://{}", sandbox::INTERNAL), "word": word}
    })
}

/// Passes on what the function logged to the project's logs.
fn log(function: &Function, caller: Option<&Caller>, answer: &Answer) {
    for one in answer.logs.as_array().into_iter().flatten() {
        let level = match one["level"].as_str() {
            Some("error") => "error",
            Some("warn" | "warning") => "warning",
            _ => "info",
        };
        kernel::trace::say(kernel::trace::Line {
            user: caller.map(|c| c.id.clone()),
            fields: json!({"function": function.name}),
            ..kernel::trace::line(
                "functions",
                level,
                one["message"].as_str().unwrap_or_default(),
            )
        });
    }
}
