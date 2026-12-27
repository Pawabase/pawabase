//! `/storage/v1/move` and `/storage/v1/copy`: giving a file another name or bucket, or a twin.

use crate::engine::Json;
use crate::engine::{Ctx, Result};
use ax1s_http::{Path, post, routes};
use serde_json::Value;
use std::sync::Arc;

use crate::files::{objects::transfer::TransferRequest, state::Files};

/// `POST /storage/v1/move/{bucket}/{key}`: gives a file another name or bucket. Links people
/// were given to the file end with its old name.
#[post("/storage/v1/move/{bucket}/{*key}")]
pub async fn rename(
    files: Arc<Files>,
    ctx: Ctx,
    Path((bucket, key)): Path<(String, String)>,
    Json(target): Json<TransferRequest>,
) -> Result<Json<Value>> {
    files.transfer(&ctx, &bucket, &key, target, true).await
}

/// `POST /storage/v1/copy/{bucket}/{key}`: a second file with the same bytes, which belongs to
/// whoever copied it.
#[post("/storage/v1/copy/{bucket}/{*key}")]
pub async fn copy(
    files: Arc<Files>,
    ctx: Ctx,
    Path((bucket, key)): Path<(String, String)>,
    Json(target): Json<TransferRequest>,
) -> Result<Json<Value>> {
    files.transfer(&ctx, &bucket, &key, target, false).await
}
