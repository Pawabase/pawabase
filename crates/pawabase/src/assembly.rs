//! Puts the parts together: their migrations into one list, their routes into one router.
//!
//! A part is a crate with a `MIGRATIONS` list and an `install` function. To add one, name it in
//! both places below; nothing else in this crate has to change.

use std::sync::Arc;

use axum::Router;
use kernel::{App, db::Migrations};

use crate::{hooks, routes};

/// Every part's changes to the database, in the order they run.
///
/// Later parts may refer to tables of earlier ones, so new parts go to the end.
pub const MIGRATIONS: &[Migrations] = &[
    routes::MIGRATIONS,
    tablo::MIGRATIONS,
    realtime::MIGRATIONS,
    files::MIGRATIONS,
    auth::MIGRATIONS,
    functions::MIGRATIONS,
    mail::MIGRATIONS,
    studio::MIGRATIONS,
];

/// Installs every part and gives back the router that answers for all of them.
///
/// Installing starts a part's background work and shares what other parts may use through the
/// kernel. Functions come first, because sign-in is connected to them before it takes a request.
pub async fn parts(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    let functions = functions::install(app).await?;
    hooks::connect(app);
    Ok(Router::new()
        .merge(routes::routes())
        .merge(tablo::install(app).await?)
        .merge(realtime::install(app).await?)
        .merge(files::install(app).await?)
        .merge(auth::install(app).await?)
        .merge(functions)
        .merge(mail::install(app).await?)
        .merge(studio::routes()))
}
