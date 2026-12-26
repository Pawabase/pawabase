//! Puts an answer together out of a file, what was asked, and the bytes in the store.

use axum::{
    body::Body,
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::Response,
};
use chrono::SubsecRound;
use kernel::{Error, Result};

use crate::{
    delivery::{
        conditions::{RequestedRange, is_unchanged, names_etag, parse_http_date, parse_range},
        headers::{Delivery, disposition, write_headers},
    },
    objects::model::Object,
    state::Files,
};

impl Files {
    /// Sends a file the caller was already allowed to have: whole, in part, or as "not
    /// modified".
    pub async fn serve(
        &self,
        object: &Object,
        how: Delivery,
        asked: &HeaderMap,
    ) -> Result<Response> {
        let text = |name| asked.get(name).and_then(|v: &HeaderValue| v.to_str().ok());
        let (size, disposition) = (
            object.size as u64,
            disposition(&object.content_type, &object.name, how.save.as_deref()),
        );
        let mut response = Response::new(Body::empty());
        write_headers(
            &mut response,
            &object.content_type,
            &disposition,
            &object.etag,
            object.updated_at,
            how.cache,
        );
        if object.metadata.as_object().is_some_and(|m| !m.is_empty())
            && let Ok(value) = HeaderValue::from_bytes(object.metadata.to_string().as_bytes())
        {
            response.headers_mut().insert("x-pawabase-metadata", value);
        }
        response
            .headers_mut()
            .insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
        if text(header::IF_MATCH).is_some_and(|list| !names_etag(list, &object.etag)) {
            return Err(Error::new(
                StatusCode::PRECONDITION_FAILED,
                "changed",
                "The file is not the one you know.",
            ));
        }
        if is_unchanged(asked, &object.etag, object.updated_at) {
            *response.status_mut() = StatusCode::NOT_MODIFIED;
            return Ok(response);
        }
        // a part of another version is of no use
        let same = text(header::IF_RANGE).is_none_or(|v| {
            v.trim_matches('"') == object.etag && !v.starts_with("W/")
                || parse_http_date(v).is_some_and(|d| d == object.updated_at.trunc_subsecs(0))
        });
        let part = if same && !how.head {
            parse_range(text(header::RANGE), size)
        } else {
            RequestedRange::Whole
        };
        let (first, length) = match part {
            RequestedRange::Whole => (0, size),
            RequestedRange::From(first, last) => {
                *response.status_mut() = StatusCode::PARTIAL_CONTENT;
                response.headers_mut().insert(
                    header::CONTENT_RANGE,
                    HeaderValue::from_str(&format!("bytes {first}-{last}/{size}"))
                        .map_err(Error::internal)?,
                );
                (first, last + 1 - first)
            }
            RequestedRange::Nowhere => {
                let mut refused = axum::response::IntoResponse::into_response(Error::new(
                    StatusCode::RANGE_NOT_SATISFIABLE,
                    "no_such_range",
                    format!("The file has {size} bytes."),
                ));
                refused.headers_mut().insert(
                    header::CONTENT_RANGE,
                    HeaderValue::from_str(&format!("bytes */{size}")).map_err(Error::internal)?,
                );
                return Ok(refused);
            }
        };
        response
            .headers_mut()
            .insert(header::CONTENT_LENGTH, HeaderValue::from(length));
        if how.head || length == 0 {
            return Ok(response);
        }
        let bytes = self
            .store
            .get(&object.blob, first, first + length - 1)
            .await?
            .ok_or_else(|| {
                Error::internal(format!(
                    "the bytes of {}/{} ({}) are not in the store",
                    object.bucket, object.name, object.blob
                ))
            })?;
        *response.body_mut() = Body::from_stream(bytes);
        Ok(response)
    }
}
