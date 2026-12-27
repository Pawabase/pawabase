//! Postgres, with `tokio-postgres` and prepared statements that are kept.

mod errors;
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
use session::PgSession;
use std::sync::Arc;
use tls::Tls;

struct PgPool {
    pool: deadpool_postgres::Pool,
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
    let settings = ManagerConfig { recycling_method: RecyclingMethod::Fast };
    let pool =
        deadpool_postgres::Pool::builder(Manager::from_config(config, tls.clone(), settings))
            .max_size(options.connections)
            .wait_timeout(Some(options.timeout))
            .runtime(Runtime::Tokio1)
            .build()?;
    Ok(Arc::new(PgPool { pool, tls }))
}

impl PgPool {
    async fn take(&self) -> Result<PgSession> {
        match self.pool.get().await {
            Ok(client) => Ok(PgSession::new(client, self.tls.clone())),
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

    fn try_lock<'a>(&'a self, name: &'a str) -> Later<'a, Option<Box<dyn Held>>> {
        Box::pin(async move { lock::take(self.take().await?, name).await })
    }
}
