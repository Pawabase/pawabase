//! Postgres, with `tokio-postgres` and prepared statements that are kept.
//!
//! [`Db::postgres`](crate::Db::postgres) gives a connection as that library has it.

mod errors;
mod listen;
mod lock;
mod read;
mod session;
mod tls;
mod write;

use crate::{
    Engine, Error, Later, Options, Result,
    engine::{Held, Pool, Session, Use},
    error,
};
use deadpool_postgres::{Manager, ManagerConfig, PoolError, RecyclingMethod, Runtime};
pub use listen::Listener;
use session::PgSession;
use std::sync::Arc;
use tls::Tls;
pub use tokio_postgres;

/// A connection that goes back to the others when it is dropped.
pub type Connection = deadpool_postgres::Object;

/// What an error of `tokio_postgres` means, as everything else here says it.
pub fn explain(error: tokio_postgres::Error) -> Error {
    errors::query(error)
}

/// Takes a connection away from the others: it is closed when it is dropped.
pub fn forget(connection: Connection) -> deadpool_postgres::ClientWrapper {
    Connection::take(connection)
}

/// Statements one connection keeps before it begins again.
const MOST_STATEMENTS: usize = 400;

struct PgPool {
    pool: deadpool_postgres::Pool,
    config: tokio_postgres::Config,
    tls: Tls,
}

pub(crate) fn connect(options: &Options) -> Result<Arc<dyn Pool>> {
    let (url, tls) = tls::read(&options.url)?;
    let mut config: tokio_postgres::Config = url.parse().map_err(|error| {
        Error::invalid("The address of the Postgres database is not right.").because(error)
    })?;
    if config.get_connect_timeout().is_none() {
        config.connect_timeout(options.timeout);
    }
    if let Some((user, password)) = &options.sign_in {
        config.user(user).password(password);
    }
    if !options.settings.is_empty() {
        let given = config.get_options().unwrap_or_default().to_owned();
        let all = options.settings.iter().fold(given, |all, (name, value)| {
            // A space or a backslash in a value has to be marked.
            let value = value.replace('\\', "\\\\").replace(' ', "\\ ");
            format!("{all} -c {name}={value}")
        });
        config.options(all.trim());
    }
    let recycling_method =
        if options.forget { RecyclingMethod::Clean } else { RecyclingMethod::Fast };
    let settings = ManagerConfig { recycling_method };
    let pool = deadpool_postgres::Pool::builder(Manager::from_config(
        config.clone(),
        tls.clone(),
        settings,
    ))
    .max_size(options.connections)
    .wait_timeout(Some(options.wait.unwrap_or(options.timeout)))
    .runtime(Runtime::Tokio1)
    .build()?;
    Ok(Arc::new(PgPool { pool, config, tls }))
}

impl PgPool {
    async fn take(&self) -> Result<PgSession> {
        Ok(PgSession::new(self.client().await?, self.tls.clone()))
    }

    async fn client(&self) -> Result<Connection> {
        match self.pool.get().await {
            Ok(client) => {
                if client.statement_cache.size() > MOST_STATEMENTS {
                    client.statement_cache.clear();
                }
                Ok(client)
            }
            Err(PoolError::Timeout(_)) => Err(error::busy()),
            Err(PoolError::Backend(error)) => Err(errors::connecting(error)),
            Err(error) => Err(error::unreachable(error)),
        }
    }
}

impl Pool for PgPool {
    fn engine(&self) -> Engine {
        Engine::Postgres
    }

    fn session(&self, _: Use) -> Later<'_, Box<dyn Session>> {
        Box::pin(async { Ok(Box::new(self.take().await?) as Box<dyn Session>) })
    }

    fn listen<'a>(&'a self, channel: &'a str) -> Later<'a, Listener> {
        Box::pin(Listener::new(&self.config, self.tls.clone(), channel))
    }

    fn postgres(&self) -> Later<'_, Connection> {
        Box::pin(self.client())
    }

    fn try_lock<'a>(&'a self, name: &'a str) -> Later<'a, Option<Box<dyn Held>>> {
        Box::pin(async move { lock::take(self.take().await?, name).await })
    }
}
