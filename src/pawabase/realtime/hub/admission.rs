//! Letting connections in while there is room, and taking them out of everything when they end.

use std::sync::Arc;

use crate::engine::{Error, Result};

use crate::realtime::{
    connections::connection::Connection,
    hub::registry::Hub,
    limits::Limits,
    locks::{held, write_lock},
};

impl Hub {
    /// Lets a connection in, if there is room for it.
    pub fn admit(&self, conn: &Arc<Connection>, limits: &Limits) -> Result<()> {
        let who = conn.who();
        let full = |what: &str| {
            Error::unavailable(format!("Too many connections {what}. Try again later."))
                .code("capacity")
        };
        let mut conns = write_lock(&self.conns);
        if conns.len() >= limits.connections {
            return Err(full("are open"));
        }
        if !who.service() {
            self.count(conn, format!("address:{}", who.ctx.ip), limits.per_address)
                .map_err(|_| full("from this address"))?;
            if let Some(person) = who.person()
                && self.count(conn, person, limits.per_person).is_err()
            {
                self.uncount(conn, |_| true);
                return Err(full("for this account"));
            }
        }
        conns.insert(conn.id.clone(), conn.clone());
        Ok(())
    }

    /// Counts a connection under a word, unless the word has `most` already.
    pub fn count(&self, conn: &Connection, word: String, most: usize) -> Result<(), ()> {
        let mut counted = held(&self.counted);
        let n = counted.entry(word.clone()).or_default();
        if *n >= most {
            return Err(());
        }
        *n += 1;
        held(&conn.counted).push(word);
        Ok(())
    }

    /// Takes back what a connection was counted under.
    pub fn uncount(&self, conn: &Connection, which: impl Fn(&str) -> bool) {
        let mut counted = held(&self.counted);
        held(&conn.counted).retain(|word| {
            if !which(word) {
                return true;
            }
            if let Some(n) = counted.get_mut(word) {
                *n -= 1;
                if *n == 0 {
                    counted.remove(word);
                }
            }
            false
        });
    }

    /// A connection went away.
    pub fn drop(&self, conn: &Connection) {
        conn.closed.cancel();
        if write_lock(&self.conns).remove(&conn.id).is_none() {
            return;
        }
        self.uncount(conn, |_| true);
        let on = std::mem::take(&mut *held(&conn.channels));
        for channel in on {
            self.leave(conn, &channel);
        }
    }
}
