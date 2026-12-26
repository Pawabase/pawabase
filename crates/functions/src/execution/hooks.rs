//! Other parts of the project asking a function something, such as whether someone may sign up.

use std::sync::Arc;
use std::time::Duration;

use kernel::{App, Error, Result};
use serde_json::{Value, json};

use crate::execution::{Given, run};

/// Lets another part ask a function something. What the function returns comes back; when it
/// refuses (a status of 400 or more), its message is the error.
///
/// It has two seconds, from when there is a process to run it in: after a quiet while one has to
/// start first.
pub fn asker(
    app: &Arc<App>,
) -> impl Fn(String, Value) -> futures::future::BoxFuture<'static, Result<Value>>
+ Clone
+ Send
+ Sync
+ 'static {
    const TIME: Duration = Duration::from_secs(2);
    const START: Duration = Duration::from_secs(10);
    let app = app.clone();
    move |name, payload| {
        let app = app.clone();
        Box::pin(async move {
            let functions = crate::state::of(&app)?;
            let function = functions.find(&app, &name).await?;
            if !functions.runtime.ready(START).await {
                return Err(
                    Error::unavailable("Functions are starting. Try again in a moment.")
                        .code("hook_failed"),
                );
            }
            let answer = tokio::time::timeout(
                TIME,
                run(
                    &app,
                    &functions,
                    &function,
                    None,
                    Given::json(&payload, json!({"kind": "hook"})),
                ),
            )
            .await
            .map_err(|_| {
                Error::unavailable(format!("The function \"{name}\" did not answer in time."))
                    .code("hook_failed")
            })??;
            functions
                .history
                .add(&function, "POST", "/", Some("hook"), &answer);
            if answer.again {
                return Err(
                    Error::unavailable(format!("The function \"{name}\" failed."))
                        .code("hook_failed"),
                );
            }
            if answer.status < 400 {
                return Ok(answer.data());
            }
            let said = answer.data();
            Err(Error::forbidden(
                said["message"]
                    .as_str()
                    .or(said.as_str())
                    .unwrap_or("This is not allowed."),
            )
            .code("refused"))
        })
    }
}
