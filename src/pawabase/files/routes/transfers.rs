//! `/storage/v1/move` and `/storage/v1/copy`: giving a file another name or bucket, or a twin.

use crate::engine::{Ctx, Result};
use axum::{
    Json,
    extract::{Path, State},
};
use serde_json::Value;

use crate::files::{
    objects::transfer::TransferRequest, routes::objects::FilePath, state::FilesState,
};

/// `POST /storage/v1/move/{bucket}/{key}`: gives a file another name or bucket. Links people
/// were given to the file end with its old name.
pub async fn rename(
    State(files): FilesState,
    ctx: Ctx,
    Path((bucket, key)): FilePath,
    Json(target): Json<TransferRequest>,
) -> Result<Json<Value>> {
    files.transfer(&ctx, &bucket, &key, target, true).await
}

/// `POST /storage/v1/copy/{bucket}/{key}`: a second file with the same bytes, which belongs to
/// whoever copied it.
pub async fn copy(
    State(files): FilesState,
    ctx: Ctx,
    Path((bucket, key)): FilePath,
    Json(target): Json<TransferRequest>,
) -> Result<Json<Value>> {
    files.transfer(&ctx, &bucket, &key, target, false).await
}
