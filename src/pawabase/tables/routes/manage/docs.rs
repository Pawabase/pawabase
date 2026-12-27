//! `/rest/v1/manage/openapi` and `/types`: what the data API looks like, for tools.

use ax1s_http::{get};
use crate::engine::{Json};
use std::sync::Arc;

use crate::engine::{Admin, App};
use serde_json::Value;

use crate::tables::docs::{openapi, typescript};

/// `GET …/manage/openapi`: the data API as an OpenAPI document.
#[get("/openapi")]
pub async fn openapi(app: Arc<App>, _: Admin) -> Json<Value> {
    Json(openapi::describe(&app))
}

/// `GET …/manage/types`: the tables as TypeScript, as one JSON string.
#[get("/types")]
pub async fn types(app: Arc<App>, _: Admin) -> Json<String> {
    Json(typescript::render(&app))
}
