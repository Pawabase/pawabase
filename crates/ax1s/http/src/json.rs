//! JSON, in both directions.

use crate::{Body, Error, FromRequest, IntoResponse, Request, Response, Result};
use http::{HeaderMap, HeaderValue, header::CONTENT_TYPE};
use serde::{Serialize, de::DeserializeOwned};

/// JSON. As an argument it reads the body, and as an answer it writes one.
///
/// ```
/// use ax1s_http::Json;
/// #[derive(serde::Deserialize, serde::Serialize)]
/// struct User { name: String }
///
/// async fn create(Json(user): Json<User>) -> Json<User> {
///     Json(user)
/// }
/// ```
#[derive(Debug, Clone, Copy, Default)]
pub struct Json<T>(pub T);

impl<T: DeserializeOwned> FromRequest for Json<T> {
    async fn from_request(req: Request) -> Result<Self> {
        let (parts, body) = req.into_parts();
        read(&parts.headers, body).await.map(Json)
    }
}

pub(crate) async fn read<T: DeserializeOwned>(headers: &HeaderMap, body: Body) -> Result<T> {
    // A page of another site can send a form or text without asking. JSON it cannot.
    let kind = headers.get(CONTENT_TYPE).and_then(|kind| kind.to_str().ok());
    if !kind.is_some_and(is_json) {
        let error = Error::invalid("Send JSON, with content-type: application/json.");
        return Err(error.code("not_json").with_status(415));
    }
    let body = body.bytes(usize::MAX).await?;
    serde_json::from_slice(&body).map_err(|error| {
        Error::invalid(format!("The JSON is not right: {error}.")).code("invalid_json")
    })
}

fn is_json(kind: &str) -> bool {
    let kind = kind.split(';').next().unwrap_or_default().trim();
    kind.eq_ignore_ascii_case("application/json")
        || (kind.len() > 5 && kind.is_char_boundary(kind.len() - 5))
            && kind[kind.len() - 5..].eq_ignore_ascii_case("+json")
}

impl<T: Serialize> IntoResponse for Json<T> {
    fn into_response(self) -> Response {
        let mut text = Vec::with_capacity(128);
        match serde_json::to_writer(&mut text, &self.0) {
            Ok(()) => {
                let mut answer = Response::new(Body::from(text));
                answer
                    .headers_mut()
                    .insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
                answer
            }
            Err(error) => Error::from(error).into_response(),
        }
    }
}
