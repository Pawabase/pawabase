//! JSON in requests and answers, with our own words for what is wrong with it.

use ax1s_http::{FromRequest, IntoResponse, Request, RequestExt, Response};
use serde::{Serialize, de::DeserializeOwned};
use serde_json::error::Category;

use crate::engine::Error;

/// JSON. As an argument it reads the body, and as an answer it writes one.
///
/// What is not JSON at all is a 400. JSON that is not what the handler needs is a 422: a program
/// can tell a broken request from a wrong one.
#[derive(Clone, Copy, Debug, Default)]
pub struct Json<T>(pub T);

impl<T: DeserializeOwned> FromRequest for Json<T> {
    async fn from_request(req: Request) -> ax1s_http::Result<Self> {
        if !req.header("content-type").is_some_and(is_json) {
            let kind = ax1s_http::Status::UNSUPPORTED_MEDIA_TYPE;
            let message = "Send JSON, with content-type: application/json.";
            return Err(Error::new(kind, "not_json", message).into_http());
        }
        // The route's limit is on the body already.
        let body = req.into_body().bytes(usize::MAX).await?;
        serde_json::from_slice(&body).map(Json).map_err(|error| wrong(&error).into_http())
    }
}

/// JSON that may be left out: nothing is `None`.
#[derive(Clone, Copy, Debug, Default)]
pub struct Maybe<T>(pub Option<T>);

impl<T: DeserializeOwned> FromRequest for Maybe<T> {
    async fn from_request(req: Request) -> ax1s_http::Result<Self> {
        match req.header("content-type") {
            None => Ok(Self(None)),
            Some(_) => Json::from_request(req).await.map(|Json(it)| Self(Some(it))),
        }
    }
}

fn wrong(error: &serde_json::Error) -> Error {
    match error.classify() {
        Category::Data => Error::new(
            ax1s_http::Status::UNPROCESSABLE_ENTITY,
            "validation_failed",
            format!("That does not fit: {error}."),
        ),
        _ => Error::invalid(format!("The body is not JSON: {error}.")).code("invalid_json"),
    }
}

fn is_json(kind: &str) -> bool {
    let kind = kind.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
    kind == "application/json" || (kind.starts_with("application/") && kind.ends_with("+json"))
}

impl<T: Serialize> IntoResponse for Json<T> {
    fn into_response(self) -> Response {
        ax1s_http::Json(self.0).into_response()
    }
}
