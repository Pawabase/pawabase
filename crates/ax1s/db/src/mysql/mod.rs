//! MySQL 8, with `mysql_async` and prepared statements that are kept.

mod errors;
mod lock;
mod session;
mod values;

use crate::{
    Engine, Error, Later, Options, Result,
    engine::{Held, Pool, Session, Use},
};
use mysql_async::{Opts, OptsBuilder, PoolConstraints, PoolOpts};
use session::MySession;
use std::{sync::Arc, time::Duration};

struct MyPool(mysql_async::Pool);

pub(crate) fn connect(options: &Options) -> Result<Arc<dyn Pool>> {
    // Two libraries of encryption in one program make the first connection fail, unless one is
    // chosen. If the program has chosen already, that stays.
    #[cfg(feature = "tls")]
    #[allow(deprecated)] // `ring` builds everywhere without other tools.
    let _ = rustls::crypto::ring::default_provider().install_default();

    let url = match options.url.strip_prefix("mariadb:") {
        Some(rest) => format!("mysql:{rest}"),
        None => options.url.clone(),
    };
    let opts = Opts::from_url(&url).map_err(|error| {
        Error::invalid("The address of the MySQL database is not right.").because(error)
    })?;
    let most = PoolConstraints::new(0, options.connections).unwrap_or_default();
    let builder = OptsBuilder::from_opts(opts)
        .pool_opts(
            PoolOpts::new()
                .with_constraints(most)
                .with_reset_connection(false)
                // Without this every connection is closed after one use.
                .with_inactive_connection_ttl(Duration::from_secs(300)),
        )
        // Count the rows that were found, as other databases do, not only those that differ now.
        .client_found_rows(true)
        .stmt_cache_size(256)
        .setup(vec!["set time_zone = '+00:00', transaction_isolation = 'READ-COMMITTED'"]);
    Ok(Arc::new(MyPool(mysql_async::Pool::new(builder))))
}

impl MyPool {
    async fn take(&self) -> Result<MySession> {
        let connection = self.0.get_conn().await.map_err(errors::connecting)?;
        Ok(MySession::new(connection, self.0.clone()))
    }
}

impl Pool for MyPool {
    fn engine(&self) -> Engine {
        Engine::MySql
    }

    fn session(&self, _: Use) -> Later<'_, Box<dyn Session>> {
        Box::pin(async { Ok(Box::new(self.take().await?) as Box<dyn Session>) })
    }

    fn try_lock<'a>(&'a self, name: &'a str) -> Later<'a, Option<Box<dyn Held>>> {
        Box::pin(async move { lock::take(self.take().await?, name).await })
    }
}
