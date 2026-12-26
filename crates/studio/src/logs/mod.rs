//! What Traffic, Logs and Analytics ask: counts, lists of requests and lines, slow statements, errors and how the machine does.
//!
//! Two kinds of tables are behind it. `control.sums` and `control.dims` hold counts by the minute or so, and answer every chart quickly however much there
//! was; `control.requests` and `control.lines` hold the requests and lines themselves, and are only read by a search or for one request.

use kernel::{Error, Result};
use serde_json::Value;

use crate::answer::nothing;
use crate::client::Studio;
use crate::request::{Asked, asked, number};

mod breakdown;
mod columns;
mod compute;
mod errors;
mod overview;
mod search;
mod slow;
mod stream;
mod sums;
mod times;
mod trace;

pub use errors::change;

/// Answers one address below `/logs/v1/`.
pub async fn read(studio: &Studio, path: &str, query: &Asked) -> Result<Value> {
    let minutes = number(query, "minutes", 60, 1, 90 * 1440);
    let service = asked(query, "service");
    match path {
        // counts
        "overview" => {
            overview::overview(studio, minutes, service, asked(query, "each") == Some("1")).await
        }
        "breakdown" => {
            let (by, order) = (
                asked(query, "by").unwrap_or("route"),
                asked(query, "order").unwrap_or("requests"),
            );
            breakdown::breakdown(
                studio,
                minutes,
                by,
                order,
                number(query, "limit", 25, 1, 300),
                service,
            )
            .await
        }
        "breakdown/routes" => {
            let service = service.ok_or_else(|| Error::invalid("Say which service."))?;
            breakdown::routes(
                studio,
                minutes,
                service,
                number(query, "limit", 200, 1, 300),
            )
            .await
        }
        "breakdown/one" => {
            breakdown::one(
                studio,
                minutes,
                asked(query, "by").unwrap_or("route"),
                asked(query, "name").unwrap_or(""),
            )
            .await
        }
        "usage" => overview::usage(studio, query).await,
        // requests and lines
        "stream" => stream::stream(studio, query, None).await,
        "requests" => stream::stream(studio, query, Some("request")).await,
        "logs" => stream::stream(studio, query, Some("log")).await,
        "stream/volume" => stream::volume(studio, query).await,
        "trace" => trace::trace(studio, asked(query, "id").unwrap_or("")).await,
        "errors" => errors::errors(studio, query).await,
        // the machine and the database
        "compute" => compute::compute(studio, minutes).await,
        "slow-queries" => {
            slow::slow(
                studio,
                minutes,
                number(query, "over", 100, 1, 600_000) as f64,
                number(query, "limit", 50, 1, 300),
                service,
            )
            .await
        }
        "metrics" => match asked(query, "name") {
            None => compute::metrics(studio).await,
            Some(name) => compute::metric(studio, minutes, name, service).await,
        },
        _ => Err(nothing()),
    }
}
