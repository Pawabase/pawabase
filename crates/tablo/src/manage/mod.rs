use std::sync::Arc;
use axum::Router;
use kernel::App;
pub fn routes() -> Router<Arc<App>> { Router::new() }
