//! Named locks of MySQL. They belong to a connection, and end with it.

use super::session::MySession;
use crate::{
    Later, Result,
    engine::{Held, Session},
    sql,
};

struct MyLock {
    session: MySession,
    name: String,
}

// Names are shared by all databases of a server and short, so this makes one of the database, the
// name and always 40 letters.
pub async fn take(mut session: MySession, name: &str) -> Result<Option<Box<dyn Held>>> {
    let taken = sql!("select get_lock(sha1(concat(database(), '/', {name})), 0)");
    let taken = session.fetch(taken).await?.first_mut().map(|row| row.take_at(0)).transpose()?;
    if taken != Some(1) {
        return Ok(None);
    }
    session.keep(true);
    Ok(Some(Box::new(MyLock { session, name: name.to_owned() })))
}

impl Held for MyLock {
    fn release(mut self: Box<Self>) -> Later<'static, ()> {
        Box::pin(async move {
            let name = &self.name;
            self.session
                .fetch(sql!("select release_lock(sha1(concat(database(), '/', {name})))"))
                .await?;
            self.session.keep(false);
            Ok(())
        })
    }
}
