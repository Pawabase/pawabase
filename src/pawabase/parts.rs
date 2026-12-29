//! Puts the parts together: their migrations into one list, their routes into one list.
//!
//! A part is a crate with a `MIGRATIONS` list and an `install` function. To add one, name it in
//! both places below; nothing else in this crate has to change.

use std::sync::Arc;

use ax1s_http::{Options, options};

use crate::engine::{App, db::Migrations};

use crate::{control::routes, server::hooks};

/// Every part's changes to the database, in the order they run.
///
/// Later parts may refer to tables of earlier ones, so new parts go to the end.
pub const MIGRATIONS: &[Migrations] = &[
    routes::MIGRATIONS,
    crate::tables::MIGRATIONS,
    crate::realtime::MIGRATIONS,
    crate::files::MIGRATIONS,
    crate::auth::MIGRATIONS,
    crate::functions::MIGRATIONS,
    crate::mail::MIGRATIONS,
    crate::studio::MIGRATIONS,
];

/// Installs every part and gives back the routes of all of them, and what they share.
///
/// Installing starts a part's background work and shares what other parts may use through the
/// engine. Functions come first, because sign-in is connected to them before it takes a request.
pub async fn parts(app: &Arc<App>) -> anyhow::Result<Options> {
    let functions = crate::functions::install(app).await?;
    hooks::connect(app);
    crate::studio::install(app);
    Ok(options! {
        routes: [routes::routes(), crate::studio::routes()],
        with: [
            crate::tables::install(app).await?,
            crate::realtime::install(app).await?,
            crate::files::install(app).await?,
            crate::auth::install(app).await?,
            functions,
            crate::mail::install(app).await?,
        ],
    })
}
