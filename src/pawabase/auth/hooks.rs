//! A project's own say in sign-ups and tokens: functions of its own, asked in between.
//!
//! This part does not know who runs functions. The program says so once, through [`set_hooks`].

use std::{
    sync::{Arc, RwLock},
    time::Duration,
};

use crate::engine::{Error, Result};
use serde_json::{Map, Value};

/// How long an answer is waited for.
///
/// Whoever runs the function gives it two seconds. This is for when that one does not answer at
/// all, and leaves time for functions to start.
const PATIENCE: Duration = Duration::from_secs(13);

/// What a function may add to a token, in bytes: tokens travel with every request.
const MOST_CLAIMS: usize = 4 << 10;

/// Whoever can call a function by its name.
#[async_trait::async_trait]
pub trait Hooks: Send + Sync {
    async fn ask(&self, function: &str, payload: Value) -> anyhow::Result<Value>;
}

/// Who answers, once it is known.
static HOOKS: RwLock<Option<Arc<dyn Hooks>>> = RwLock::new(None);

/// Say who answers. The program does this once, when it puts the parts together.
pub fn set_hooks(hooks: Arc<dyn Hooks>) {
    *HOOKS.write().unwrap_or_else(|e| e.into_inner()) = Some(hooks);
}

/// Asks a function, and gives up when it takes too long.
async fn ask(function: &str, payload: Value) -> anyhow::Result<Value> {
    let hooks = HOOKS
        .read()
        .unwrap_or_else(|e| e.into_inner())
        .clone()
        .ok_or_else(|| anyhow::anyhow!("nobody runs functions here"))?;
    tokio::time::timeout(PATIENCE, hooks.ask(function, payload))
        .await
        .map_err(|_| anyhow::anyhow!("it took too long"))?
}

/// Asks whether someone may sign up. Only a clear `{"allow": true}` lets a sign-up through: a
/// function that fails refuses it.
pub async fn before_signup(function: Option<&str>, payload: Value) -> Result<()> {
    let Some(function) = function else {
        return Ok(());
    };
    match ask(function, payload).await {
        Ok(answer) if answer.get("allow") == Some(&Value::Bool(true)) => Ok(()),
        Ok(answer) => Err(Error::forbidden(
            answer
                .get("message")
                .and_then(Value::as_str)
                .map(|m| m.chars().take(300).collect())
                .unwrap_or_else(|| String::from("This sign-up was refused.")),
        )
        .code("signup_refused")),
        Err(error) => {
            tracing::error!(function, error = %format!("{error:#}"), "before_signup did not answer; \
                the sign-up was refused");
            Err(Error::unavailable(
                "Signing up does not work right now. Try \
                    again in a moment.",
            )
            .code("signup_unavailable"))
        }
    }
}

/// What a function adds to a token: only `claims`, which say nothing about who someone is or what
/// they may do here. A function that fails adds nothing, and the sign-in goes on.
pub async fn before_token(function: Option<&str>, payload: Value) -> Map<String, Value> {
    let Some(function) = function else {
        return Map::new();
    };
    match ask(function, payload).await {
        Ok(mut answer) => match answer.get_mut("claims").map(Value::take) {
            Some(claims) if claims.to_string().len() > MOST_CLAIMS => {
                tracing::error!(
                    function,
                    "before_token gave more than 4 KB; \
                        nothing was added"
                );
                Map::new()
            }
            Some(Value::Object(claims)) => claims,
            _ => Map::new(),
        },
        Err(error) => {
            tracing::error!(function, error = %format!("{error:#}"), "before_token did not answer; \
                nothing was added");
            Map::new()
        }
    }
}
