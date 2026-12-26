//! Advisory locks. They belong to a connection, and end with it.

use super::session::PgSession;
use crate::{
    Later, Result,
    engine::{Held, Session},
    sql,
};

struct PgLock {
    session: PgSession,
    name: String,
}

pub async fn take(mut session: PgSession, name: &str) -> Result<Option<Box<dyn Held>>> {
    let taken = sql!("select pg_try_advisory_lock(hashtextextended({name}, 0))");
    let taken = session.fetch(taken).await?.first_mut().map(|row| row.take_at(0)).transpose()?;
    if taken != Some(true) {
        return Ok(None);
    }
    session.keep();
    Ok(Some(Box::new(PgLock { session, name: name.to_owned() })))
}

impl Held for PgLock {
    fn release(mut self: Box<Self>) -> Later<'static, ()> {
        Box::pin(async move {
            let name = &self.name;
            self.session
                .fetch(sql!("select pg_advisory_unlock(hashtextextended({name}, 0))"))
                .await?;
            self.session.give_back();
            Ok(())
        })
    }
}
