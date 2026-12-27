//! `/rest/v1/manage/openapi` and `/types`: what the data API looks like, for tools.

use std::sync::Arc;

use crate::engine::{Admin, App};
use axum::{Json, extract::State};
use serde_json::Value;

use crate::tables::docs::{openapi, typescript};

/// `GET …/manage/openapi`: the data API as an OpenAPI document.
pub async fn openapi(State(app): State<Arc<App>>, _: Admin) -> Json<Value> {
    Json(openapi::describe(&app))
}

/// `GET …/manage/types`: the tables as TypeScript, as one JSON string.
pub async fn types(State(app): State<Arc<App>>, _: Admin) -> Json<String> {
    Json(typescript::render(&app))
}
