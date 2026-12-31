//! Changes to the database: each part brings its own, and each runs once.
//!
//! To change a table, add a file with the next number to the part's `migrations/` and name it in
//! its list. Never change one that was released: where it ran already, it does not run again.

use ax1s_db::sql;

use super::connect::patient;
use crate::engine::{Error, Result, settings::Settings};

/// `(name, sql)`; names sort in the order they run within a part, and never change.
pub type Migrations = &'static [(&'static str, &'static str)];

/// The engine's own, which run before every part's.
pub const MIGRATIONS: Migrations = &[
    ("kernel/0001_base", include_str!("../migrations/0001_base.sql")),
    ("kernel/0002_again", include_str!("../migrations/0002_again.sql")),
    ("kernel/0003_keys", include_str!("../migrations/0003_keys.sql")),
    ("kernel/0004_usage", include_str!("../migrations/0004_usage.sql")),
    ("kernel/0005_follow", include_str!("../migrations/0005_follow.sql")),
];

/// Runs what did not run yet, on a connection of its own.
pub async fn migrate(settings: &Settings, parts: &[Migrations]) -> Result<()> {
    let db = patient(settings).await?;
    // The lock lets one server at a time through: several may start together after an update. It
    // is the connection's, and there is only one, so it is let go of when we fail, too.
    db.script(
        "SELECT pg_advisory_lock(7241001);
        CREATE SCHEMA IF NOT EXISTS pb;
        CREATE TABLE IF NOT EXISTS pb.migrations (
            name text PRIMARY KEY,
            at timestamptz NOT NULL DEFAULT now()
        )",
    )
    .await?;
    let done: Vec<String> = db.values(sql!("SELECT name FROM pb.migrations")).await?;
    for (name, text) in parts.iter().flat_map(|part| part.iter()) {
        if done.iter().any(|done| done == name) {
            continue;
        }
        let tx = db.begin().await?;
        tx.script(text)
            .await
            .map_err(|error| Error::internal(format!("migration {name}: {error:?}")))?;
        tx.run(sql!("INSERT INTO pb.migrations (name) VALUES ({name})")).await?;
        tx.commit().await?;
        tracing::info!(name, "database changed");
    }
    db.script("SELECT pg_advisory_unlock(7241001)").await?;
    Ok(())
}
