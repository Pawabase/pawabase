//! The database: a pool, and the changes each part makes to it, once and in order.

use std::{str::FromStr, time::Duration};
use anyhow::{Context, Result};
use deadpool_postgres::{Manager, ManagerConfig, Object, Pool, PoolConfig, RecyclingMethod, Runtime, Timeouts};
use tokio_postgres::{Config, NoTls, config::SslMode};
use tokio_postgres_rustls::MakeRustlsConnect;
use crate::settings::Settings;

/// `(name, sql)`; names sort in the order they run within a part, and never change.
pub type Migrations = &'static [(&'static str, &'static str)];
pub const MIGRATIONS: Migrations = &[("kernel/0001_base", include_str!("../migrations/0001_base.sql"))];
/// Prepared statements one connection keeps before it starts again: filters make many shapes.
const MOST_STATEMENTS: usize = 400;

pub fn config(settings: &Settings, statement_timeout: Option<Duration>) -> Result<Config> {
    let mut config = Config::from_str(&settings.database_url).context("DATABASE_URL")?;
    let limit = statement_timeout.map_or(0, |t| t.as_millis());
    config.application_name("pawabase").connect_timeout(Duration::from_secs(5)).keepalives_idle(Duration::from_secs(30))
        .options(format!("-c statement_timeout={limit} -c idle_in_transaction_session_timeout=60000 -c search_path=public -c timezone=UTC"));
    Ok(config)
}
pub fn tls() -> MakeRustlsConnect {
    let roots = rustls::RootCertStore { roots: webpki_roots::TLS_SERVER_ROOTS.to_vec() };
    MakeRustlsConnect::new(rustls::ClientConfig::builder_with_provider(rustls::crypto::ring::default_provider().into()).with_safe_default_protocol_versions().expect("ring knows them").with_root_certificates(roots).with_no_client_auth())
}
pub fn pool(settings: &Settings) -> Result<Pool> {
    let config = config(settings, Some(settings.statement_timeout))?;
    let how = ManagerConfig { recycling_method: RecyclingMethod::Fast };
    let manager = if config.get_ssl_mode() == SslMode::Require { Manager::from_config(config, tls(), how) } else { Manager::from_config(config, NoTls, how) };
    Ok(Pool::builder(manager).config(PoolConfig {
        max_size: settings.database_connections,
        timeouts: Timeouts { wait: Some(Duration::from_secs(10)), create: Some(Duration::from_secs(8)), recycle: Some(Duration::from_secs(5)) }, ..Default::default()
    }).runtime(Runtime::Tokio1).build()?)
}
/// Run before preparing SQL whose shape came from a request.
pub fn tidy(client: &Object) { if client.statement_cache.size() > MOST_STATEMENTS { client.statement_cache.clear(); } }

pub async fn migrate(settings: &Settings, parts: &[Migrations]) -> Result<()> {
    let config = config(settings, None)?;
    let mut tries = 0;
    let mut client = loop {
        let made = if config.get_ssl_mode() == SslMode::Require { config.connect(tls()).await.map(|(c, run)| { tokio::spawn(run); c }) } else { config.connect(NoTls).await.map(|(c, run)| { tokio::spawn(run); c }) };
        match made {
            Ok(client) => break client,
            Err(error) if tries < 30 => { tries += 1; if tries == 1 { tracing::info!(%error, "waiting for the database"); } tokio::time::sleep(Duration::from_secs(1)).await }
            Err(error) => return Err(error).context("could not reach the database"),
        }
    };
    client.batch_execute("SELECT pg_advisory_lock(7241001); CREATE SCHEMA IF NOT EXISTS pb; CREATE TABLE IF NOT EXISTS pb.migrations (name text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())").await?;
    let done: Vec<String> = client.query("SELECT name FROM pb.migrations", &[]).await?.iter().map(|r| r.get(0)).collect();
    for (name, sql) in parts.iter().flat_map(|p| p.iter()).filter(|(name, _)| !done.iter().any(|d| d == name)) {
        let change = client.transaction().await?;
        change.batch_execute(sql).await.with_context(|| format!("migration {name}"))?;
        change.execute("INSERT INTO pb.migrations (name) VALUES ($1)", &[name]).await?;
        change.commit().await?;
        tracing::info!(name, "database changed");
    }
    client.batch_execute("SELECT pg_advisory_unlock(7241001)").await?;
    Ok(())
}
