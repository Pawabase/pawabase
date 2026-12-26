//! Changes to the database: each part brings its own, and each runs once.
//!
//! To change a table, add a file with the next number to the part's `migrations/` and name it in
//! its list. Never change one that was released: where it ran already, it does not run again.

use std::time::Duration;

use anyhow::{Context, Result};
use tokio_postgres::{Client, Config, NoTls, config::SslMode};

use super::{config, tls};
use crate::settings::Settings;

/// `(name, sql)`; names sort in the order they run within a part, and never change.
pub type Migrations = &'static [(&'static str, &'static str)];

/// The kernel's own, which run before every part's.
pub const MIGRATIONS: Migrations = &[
    (
        "kernel/0001_base",
        include_str!("../../migrations/0001_base.sql"),
    ),
    (
        "kernel/0002_again",
        include_str!("../../migrations/0002_again.sql"),
    ),
    (
        "kernel/0003_keys",
        include_str!("../../migrations/0003_keys.sql"),
    ),
];

/// Seconds to wait for a database that is still starting.
const PATIENCE: u32 = 30;

/// Runs what did not run yet, on a connection of its own.
pub async fn migrate(settings: &Settings, parts: &[Migrations]) -> Result<()> {
    let mut client = wait_for(&config(settings, None)?).await?;
    // The lock lets one server at a time through: several may start together after an update. It
    // is the connection's, so it is let go of when we fail, too.
    client
        .batch_execute(
            "SELECT pg_advisory_lock(7241001);
            CREATE SCHEMA IF NOT EXISTS pb;
            CREATE TABLE IF NOT EXISTS pb.migrations (
                name text PRIMARY KEY,
                at timestamptz NOT NULL DEFAULT now()
            )",
        )
        .await?;
    let done: Vec<String> = client
        .query("SELECT name FROM pb.migrations", &[])
        .await?
        .iter()
        .map(|row| row.get(0))
        .collect();
    for (name, sql) in parts.iter().flat_map(|part| part.iter()) {
        if done.iter().any(|done| done == name) {
            continue;
        }
        let change = client.transaction().await?;
        change
            .batch_execute(sql)
            .await
            .with_context(|| format!("migration {name}"))?;
        change
            .execute("INSERT INTO pb.migrations (name) VALUES ($1)", &[name])
            .await?;
        change.commit().await?;
        tracing::info!(name, "database changed");
    }
    client
        .batch_execute("SELECT pg_advisory_unlock(7241001)")
        .await?;
    Ok(())
}

/// Connects, and tries again for a while: the two are often started at the same moment.
async fn wait_for(config: &Config) -> Result<Client> {
    let mut tries = 0;
    loop {
        match connect(config).await {
            Ok(client) => return Ok(client),
            Err(error) if tries < PATIENCE => {
                tries += 1;
                if tries == 1 {
                    tracing::info!(%error, "waiting for the database");
                }
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            Err(error) => return Err(error).context("could not reach the database"),
        }
    }
}

async fn connect(config: &Config) -> Result<Client, tokio_postgres::Error> {
    if config.get_ssl_mode() == SslMode::Require {
        let (client, line) = config.connect(tls()).await?;
        tokio::spawn(line);
        Ok(client)
    } else {
        let (client, line) = config.connect(NoTls).await?;
        tokio::spawn(line);
        Ok(client)
    }
}
