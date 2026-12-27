//! What stands after the `?`, and forms.

use super::{FromParts, FromRequest};
use crate::{Error, Request, RequestExt, Result};
use http::{Uri, request::Parts};
use serde::de::DeserializeOwned;

/// What stands after the `?` of the address, in a struct of yours.
///
/// ```
/// use ax1s_http::Query;
/// #[derive(serde::Deserialize)]
/// struct Find { text: String, page: Option<u32> }
///
/// async fn search(Query(find): Query<Find>) -> String {
///     format!("{} on page {}", find.text, find.page.unwrap_or(1))
/// }
/// ```
#[derive(Debug, Clone, Copy, Default)]
pub struct Query<T>(pub T);

impl<T: DeserializeOwned> FromParts for Query<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        query(parts).map(Query)
    }
}

impl<T: DeserializeOwned> Query<T> {
    /// Reads an address that is not the one of a request.
    ///
    /// ```
    /// use ax1s_http::{Query, Uri};
    /// let Query(numbers) = Query::<Vec<(String, u8)>>::read(&Uri::from_static("/?a=1&b=2")).unwrap();
    /// assert_eq!(numbers[1], ("b".into(), 2));
    /// ```
    pub fn read(uri: &Uri) -> Result<Self> {
        read(uri).map(Self)
    }
}

pub(crate) fn query<T: DeserializeOwned>(parts: &Parts) -> Result<T> {
    read(&parts.uri)
}

fn read<T: DeserializeOwned>(uri: &Uri) -> Result<T> {
    let text = uri.query().unwrap_or_default();
    serde_urlencoded::from_str(text).map_err(|error| {
        Error::invalid(format!("The address is not right: {error}.")).code("invalid_query")
    })
}

/// A form as a web page sends it, in a struct of yours.
#[derive(Debug, Clone, Copy, Default)]
pub struct Form<T>(pub T);

impl<T: DeserializeOwned> FromRequest for Form<T> {
    async fn from_request(req: Request) -> Result<Self> {
        let kind = req.header("content-type").unwrap_or_default();
        if !kind.starts_with("application/x-www-form-urlencoded") {
            return Err(Error::invalid(
                "Send a form, with content-type: application/x-www-form-urlencoded.",
            )
            .code("not_a_form")
            .with_status(415));
        }
        let body = req.into_body().bytes(usize::MAX).await?;
        serde_urlencoded::from_bytes(&body).map(Form).map_err(|error| {
            Error::invalid(format!("The form is not right: {error}.")).code("invalid_form")
        })
    }
}
