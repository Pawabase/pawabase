//! Keys that stand for a caller: a person's own (`pbu_…`) or a machine's (`pbm_…`).
//!
//! They come where an access token would, beside the project's key. The engine only knows how they
//! start; the sign-in part says whose they are.

use std::sync::Arc;

use crate::engine::{App, Caller, Error, Result};

/// How a person's own key starts.
pub const PERSON: &str = "pbu_";
/// How a machine's key starts.
pub const MACHINE: &str = "pbm_";

/// Seconds a connection opened with such a key may last before it has to be opened again: the key
/// may have been taken back meanwhile.
pub const CONNECTION_SECONDS: i64 = 600;

/// Whoever knows whose key it is.
#[async_trait::async_trait]
pub trait Resolve: Send + Sync {
    async fn caller(&self, key: &str, ip: &str) -> Result<Caller>;
}

/// The one who answers, as the sign-in part shares it.
pub struct CallerKeys(pub Arc<dyn Resolve>);

/// Whether this is such a key and not a token.
pub fn is_caller_key(token: &str) -> bool {
    token.starts_with(PERSON) || token.starts_with(MACHINE)
}

/// Who such a key stands for now.
pub async fn caller_of(app: &App, key: &str, ip: &str) -> Result<Caller> {
    match app.shared::<CallerKeys>() {
        Some(keys) => keys.0.caller(key, ip).await,
        None => Err(Error::unauthorized("This API key does not work.").code("invalid_api_key")),
    }
}
