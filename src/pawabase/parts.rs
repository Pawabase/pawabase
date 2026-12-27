//! Puts the parts together: their migrations into one list, their routes into one router.
//!
//! A part is a crate with a `MIGRATIONS` list and an `install` function. To add one, name it in
//! both places below; nothing else in this crate has to change.

use std::sync::Arc;

use crate::engine::{App, db::Migrations};
use axum::Router;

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

/// Installs every part and gives back the router that answers for all of them.
///
/// Installing starts a part's background work and shares what other parts may use through the
/// engine. Functions come first, because sign-in is connected to them before it takes a request.
pub async fn parts(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    let functions = crate::functions::install(app).await?;
    hooks::connect(app);
    Ok(Router::new()
        .merge(routes::routes())
        .merge(crate::tables::install(app).await?)
        .merge(crate::realtime::install(app).await?)
        .merge(crate::files::install(app).await?)
        .merge(crate::auth::install(app).await?)
        .merge(functions)
        .merge(crate::mail::install(app).await?)
        .merge(crate::studio::routes()))
}
