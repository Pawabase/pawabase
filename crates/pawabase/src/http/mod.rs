//! What every request passes on its way in, and every answer on its way out.
//!
//! From the outside in: [`watch`] times and logs the request, then come the rules for other
//! websites (CORS), compression and the largest body, and then the parts' own routes. Addresses no
//! part answers are [`pages`]: Studio.

pub mod origins;
pub mod pages;
mod watch;

use std::{sync::Arc, time::Duration};

use anyhow::Result;
use axum::{Router, extract::DefaultBodyLimit, middleware::from_fn_with_state};
use kernel::{App, Ctx, Error};
use tower_http::{
    CompressionLevel,
    compression::{
        CompressionLayer, Predicate,
        predicate::{DefaultPredicate, SizeAbove},
    },
    cors::{AllowHeaders, AllowMethods, AllowOrigin, CorsLayer, ExposeHeaders},
};

use crate::request_log::Log;
use origins::Origins;

/// An answer smaller than this is sent as it is: compressing it costs more than it saves.
const SMALLEST_COMPRESSED: u16 = 1024;
/// How long a browser may remember that a website is allowed to ask.
const CORS_REMEMBERED: Duration = Duration::from_secs(86_400);

/// Puts the rules for all requests around `router`.
///
/// Also starts the task that reads the allowed websites again when they change in Studio.
pub async fn around(app: &Arc<App>, log: &Arc<Log>, router: Router) -> Result<Router> {
    let origins = Origins::follow(app).await?;
    let own = app.settings.public_url.clone();

    let cors = CorsLayer::new()
        .allow_origin(AllowOrigin::predicate(move |origin, _| {
            origin
                .to_str()
                .is_ok_and(|origin| origins.allow(origin, &own))
        }))
        .allow_methods(AllowMethods::mirror_request())
        .allow_headers(AllowHeaders::mirror_request())
        .expose_headers(ExposeHeaders::any())
        .max_age(CORS_REMEMBERED);

    // Files are sent as they are, or in the part that was asked for: compressing them would make
    // the lengths and ranges in the answer wrong.
    let not_a_file = |_: ::http::StatusCode,
                      _: ::http::Version,
                      _: &::http::HeaderMap,
                      extensions: &::http::Extensions| {
        extensions
            .get::<Ctx>()
            .is_none_or(|ctx| !ctx.path.starts_with("/storage/"))
    };
    let compress = CompressionLayer::new()
        .gzip(true)
        .quality(CompressionLevel::Fastest)
        .compress_when(
            SizeAbove::new(SMALLEST_COMPRESSED)
                .and(DefaultPredicate::new())
                .and(not_a_file),
        );

    // The last layer here is the first to see a request.
    Ok(router
        .layer(DefaultBodyLimit::max(app.settings.max_body))
        .layer(compress)
        .layer(cors)
        .layer(from_fn_with_state(log.clone(), watch::watch)))
}

/// The answer for an address nobody has.
pub async fn nothing() -> Error {
    Error::not_found("There is nothing at this address.")
}
