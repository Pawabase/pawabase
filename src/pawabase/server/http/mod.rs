//! What every request passes on its way in, and every answer on its way out.
//!
//! From the outside in: [`watch`] times and logs the request, then come the rules for other
//! websites (CORS), compression and the largest body, and then the parts' own routes. Addresses no
//! part answers are [`pages`]: Studio.

mod counted;
pub mod origins;
pub mod pages;
mod watch;

use std::sync::Arc;

use anyhow::Result;
use ax1s_http::{Middleware, Next, Options, Request};
use ax1s_middleware::{Compress, Cors};

use crate::{
    control::request_log::Log,
    engine::{App, Error},
};
use origins::Origins;

/// An answer smaller than this is sent as it is: compressing it costs more than it saves.
const SMALLEST_COMPRESSED: usize = 1024;
/// Hardly slower than sending it plain, and most of what there is to save.
const FASTEST: u32 = 1;

/// Puts the rules for all requests around `routes`.
///
/// Also starts the task that reads the allowed websites again when they change in Studio.
pub async fn around(app: &Arc<App>, log: &Arc<Log>, routes: Options) -> Result<Options> {
    let origins = Origins::follow(app).await?;
    let own = app.settings.public_url.clone();
    let cors =
        Cors::new().allow(move |origin| origins.allow(origin, &own)).expose(["*"]).max_age("1d");

    // Files are sent as they are, or in the part that was asked for: compressing them would make
    // the lengths and ranges in the answer wrong.
    let compress = Compress::new().min(SMALLEST_COMPRESSED).gzip(FASTEST).brotli(0);
    let compress = move |request: Request, next: Next| async move {
        let path = request.uri().path();
        match path.starts_with("/storage/") || path.starts_with("/studio/api/object/") {
            true => next.run(request).await,
            false => compress.call(request, next).await,
        }
    };

    let (log, app_) = (log.clone(), app.clone());
    let watch = move |request: Request, next: Next| {
        watch::watch(app_.clone(), log.clone(), request, next)
    };
    // The first is the outermost.
    Ok(Options::new()
        .wrap(watch)
        .wrap(cors)
        .wrap(compress)
        .max_body(app.settings.max_body)
        .with(routes))
}

/// The answer for an address nobody has.
pub async fn nothing() -> Error {
    Error::not_found("There is nothing at this address.")
}
