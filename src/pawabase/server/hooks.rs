//! Lets sign-in ask the project's own functions, for example whether someone may sign up.
//!
//! `auth` and `functions` do not know each other. `auth` describes what it needs as the trait
//! `crate::auth::Hooks`; this module answers it with a function call.

use std::sync::Arc;

use crate::engine::{App, Result};
use futures::future::BoxFuture;
use serde_json::{Value, json};

/// Wraps the closure that calls a function by its name, so that it can stand in for `crate::auth::Hooks`.
struct Ask<F>(F);

#[async_trait::async_trait]
impl<F> crate::auth::Hooks for Ask<F>
where
    F: Fn(String, Value) -> BoxFuture<'static, Result<Value>> + Send + Sync,
{
    async fn ask(&self, function: &str, payload: Value) -> anyhow::Result<Value> {
        match (self.0)(function.to_owned(), payload).await {
            Ok(answer) => Ok(answer),
            // The function answered, and the answer is no. Its own words are for whoever signs up.
            Err(error) if error.code == "refused" => {
                Ok(json!({"allow": false, "message": error.message}))
            }
            // It did not answer. Sign-in decides what that means.
            Err(error) => Err(anyhow::anyhow!("{}", error.message)),
        }
    }
}

/// Connects sign-in to the functions of this project. Called once, before requests are taken.
pub fn connect(app: &Arc<App>) {
    crate::auth::set_hooks(Arc::new(Ask(crate::functions::asker(app))));
}
