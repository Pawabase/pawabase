//! How to reach the database.

use anyhow::{Context, Result};
use ax1s_db::{Db, Options};
use std::time::Duration;

use crate::engine::{crypto::sha256, settings::Settings};

/// The role that SQL someone wrote runs as.
///
/// It may use the project's own tables and none of ours. The migrations make it, without a way to
/// sign in; [`open_sql`] gives it one.
pub const SQL_ROLE: &str = "pawabase_sql";

/// How long SQL someone wrote may take.
const SQL_TIMEOUT: Duration = Duration::from_secs(30);
/// How long to wait when every connection is taken.
const WAIT: Duration = Duration::from_secs(10);
/// Seconds to wait for a database that is still starting.
const PATIENCE: u32 = 30;

/// Without `limit` a statement may take as long as it needs, which is for migrations.
fn options(settings: &Settings, name: &str, limit: Option<Duration>) -> Options {
    let milliseconds = limit.map_or(0, |limit| limit.as_millis());
    // The database stops a statement itself, and says so. The other limit is for one that no
    // longer answers.
    let patience = limit.unwrap_or(Duration::from_secs(3600)) + Duration::from_secs(5);
    Db::options(&settings.database_url)
        .timeout(patience)
        .wait(WAIT)
        .setting("application_name", name)
        .setting("statement_timeout", milliseconds)
        .setting("idle_in_transaction_session_timeout", 60_000)
        .setting("search_path", "public")
        .setting("timezone", "UTC")
}

/// Our own connections, as the owner of the database.
pub async fn open(settings: &Settings) -> Result<Db> {
    Ok(options(settings, "pawabase", Some(settings.statement_timeout))
        .connections(settings.database_connections)
        .connect()
        .await
        .map_err(|error| anyhow::anyhow!("{error:?}"))?)
}

/// For migrations: one connection, and all the time they need. Tries again for a while, because
/// the two are often started at the same moment.
pub(super) async fn patient(settings: &Settings) -> Result<Db> {
    let mut tries = 0;
    loop {
        match options(settings, "pawabase", None).connections(1).connect().await {
            Ok(db) => return Ok(db),
            Err(error) if tries < PATIENCE => {
                tries += 1;
                if tries == 1 {
                    tracing::info!(error = %format!("{error:?}"), "waiting for the database");
                }
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            Err(error) => {
                return Err(anyhow::anyhow!("{error:?}")).context("could not reach the database");
            }
        }
    }
}

/// Connections for SQL someone wrote.
///
/// They sign in as a role of their own: one that was only switched to could be switched back from.
/// The role cannot sign in at first, and is let in here. Its password follows from the project's
/// secret, so every server of the project knows it and it is stored nowhere.
pub async fn open_sql(owner: &Db, settings: &Settings) -> Result<Db> {
    let password = sha256(&format!("sql role\n{}", settings.secret));
    for _ in 0..5 {
        let sql = options(settings, "pawabase sql", Some(SQL_TIMEOUT))
            .sign_in(SQL_ROLE, &password)
            .connections((settings.database_connections / 2).max(2))
            // Everything a query set is put back before the next one.
            .forget();
        if let Ok(sql) = sql.connect().await {
            return Ok(sql);
        }
        // A role's password cannot be sent beside the statement. This one is a hash in hex, so
        // there is nothing in it that could end the text.
        let change = format!("ALTER ROLE {SQL_ROLE} LOGIN PASSWORD '{password}'");
        // Two servers starting together may meet here.
        if let Err(error) = owner.script(&change).await {
            tracing::debug!(error = %format!("{error:?}"), "setting the SQL role up");
            tokio::time::sleep(Duration::from_millis(200)).await;
        }
    }
    anyhow::bail!("the role {SQL_ROLE} cannot sign in to the database")
}
