//! Lets sign-in ask the project's own functions.

use std::sync::Arc;
use futures::future::BoxFuture;
use kernel::{App, Result};
use serde_json::{Value, json};

struct Ask<F>(F);
#[async_trait::async_trait]
impl<F: Fn(String, Value) -> BoxFuture<'static, Result<Value>> + Send + Sync> auth::Hooks for Ask<F> {
    async fn ask(&self, function: &str, payload: Value) -> anyhow::Result<Value> {
        match (self.0)(function.to_owned(), payload).await {
            Ok(answer) => Ok(answer),
            // it answered, and the answer is no: its own words are for whoever signs up
            Err(error) if error.code == "refused" => Ok(json!({"allow": false, "message": error.message})),
            Err(error) => Err(anyhow::anyhow!("{}", error.message)),
        }
    }
}
pub fn connect(app: &Arc<App>) { auth::set_hooks(Arc::new(Ask(functions::asker(app)))); }
