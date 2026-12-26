//! How to reach the database, and the pools of connections to it.

use std::{str::FromStr, time::Duration};

use anyhow::{Context, Result};
use deadpool_postgres::{
    Manager, ManagerConfig, Object, Pool, PoolConfig, RecyclingMethod, Runtime, Timeouts,
};
use tokio_postgres::{Config, NoTls, config::SslMode};
use tokio_postgres_rustls::MakeRustlsConnect;

use crate::{crypto::sha256, settings::Settings};

/// The role that SQL someone wrote runs as.
///
/// It may use the project's own tables and none of ours. The migrations make it, without a way to
/// sign in; [`open_sql`] gives it one.
pub const SQL_ROLE: &str = "pawabase_sql";

/// Prepared statements one connection keeps before it starts again: filters make many shapes.
const MOST_STATEMENTS: usize = 400;
/// How long SQL someone wrote may take.
const SQL_TIMEOUT: Duration = Duration::from_secs(30);

/// How to connect as the owner of the database. Without `statement_timeout` a statement may take
/// as long as it needs, which is for migrations and for listening.
pub fn config(settings: &Settings, statement_timeout: Option<Duration>) -> Result<Config> {
    let mut config = Config::from_str(&settings.database_url).context("DATABASE_URL")?;
    let limit = statement_timeout.map_or(0, |timeout| timeout.as_millis());
    config
        .application_name("pawabase")
        .connect_timeout(Duration::from_secs(5))
        .keepalives_idle(Duration::from_secs(30))
        .options(format!(
            "-c statement_timeout={limit} -c idle_in_transaction_session_timeout=60000 \
            -c search_path=public -c timezone=UTC"
        ));
    Ok(config)
}

/// Encryption to the database, for `sslmode=require`. Certificates are checked against the
/// authorities browsers trust.
pub fn tls() -> MakeRustlsConnect {
    let roots = rustls::RootCertStore {
        roots: webpki_roots::TLS_SERVER_ROOTS.to_vec(),
    };
    let provider = rustls::crypto::ring::default_provider();
    MakeRustlsConnect::new(
        rustls::ClientConfig::builder_with_provider(provider.into())
            .with_safe_default_protocol_versions()
            .expect("ring knows them")
            .with_root_certificates(roots)
            .with_no_client_auth(),
    )
}

/// Our own connections, as the owner of the database.
pub fn pool(settings: &Settings) -> Result<Pool> {
    let config = config(settings, Some(settings.statement_timeout))?;
    build(config, RecyclingMethod::Fast, settings.database_connections)
}

/// Connections for SQL someone wrote.
///
/// They sign in as a role of their own: one that was only switched to could be switched back from.
pub fn sql_pool(settings: &Settings) -> Result<Pool> {
    let mut config = config(settings, Some(SQL_TIMEOUT))?;
    config
        .user(SQL_ROLE)
        .password(sql_password(settings))
        .application_name("pawabase sql");
    // `Clean`: everything a query set is put back before the next one.
    build(
        config,
        RecyclingMethod::Clean,
        (settings.database_connections / 2).max(2),
    )
}

fn build(config: Config, recycling_method: RecyclingMethod, most: usize) -> Result<Pool> {
    let how = ManagerConfig { recycling_method };
    let manager = if config.get_ssl_mode() == SslMode::Require {
        Manager::from_config(config, tls(), how)
    } else {
        Manager::from_config(config, NoTls, how)
    };
    let limits = PoolConfig {
        max_size: most,
        timeouts: Timeouts {
            wait: Some(Duration::from_secs(10)),
            create: Some(Duration::from_secs(8)),
            recycle: Some(Duration::from_secs(5)),
        },
        ..Default::default()
    };
    Ok(Pool::builder(manager)
        .config(limits)
        .runtime(Runtime::Tokio1)
        .build()?)
}

/// Follows from the project's secret, so every server of the project knows it and it is stored
/// nowhere.
fn sql_password(settings: &Settings) -> String {
    sha256(&format!("sql role\n{}", settings.secret))
}

/// Lets the SQL role sign in, when it cannot yet.
pub async fn open_sql(owner: &Pool, sql: &Pool, settings: &Settings) -> Result<()> {
    let mut tries = 0;
    while sql.get().await.is_err() {
        tries += 1;
        if tries > 5 {
            anyhow::bail!("the role {SQL_ROLE} cannot sign in to the database");
        }
        // A role's password cannot be sent beside the statement. This one is a hash in hex, so
        // there is nothing in it that could end the text.
        let change = format!(
            "ALTER ROLE {SQL_ROLE} LOGIN PASSWORD '{}'",
            sql_password(settings)
        );
        // Two servers starting together may meet here.
        if let Err(error) = owner.get().await?.batch_execute(&change).await {
            tracing::debug!(%error, "setting the SQL role up");
            tokio::time::sleep(Duration::from_millis(200)).await;
        }
    }
    Ok(())
}

/// Forgets a connection's prepared statements when there are too many. [`App::db`](crate::App::db)
/// does so for each connection it lends out.
pub fn tidy(client: &Object) {
    if client.statement_cache.size() > MOST_STATEMENTS {
        client.statement_cache.clear();
    }
}
