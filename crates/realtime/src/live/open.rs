//! Opening a live query, closing it, and asking it again as someone else.

use std::sync::{
    Arc, Mutex,
    atomic::{AtomicU64, Ordering},
};

use kernel::{Error, Result, crypto::sha256};
use serde_json::json;
use tokio::sync::Notify;

use crate::{
    connections::connection::Connection,
    live::{
        group::{QueryGroup, QueryHolder, group_key, result_frame},
        query::LiveQuery,
        registry::Live,
    },
    locks::held,
    state::Realtime,
    tables::visible,
};

impl Live {
    /// Opens a live query, or puts another in the place of one with the same id. `opened` is
    /// called between its being allowed and its first answer.
    pub async fn open(
        realtime: &Arc<Realtime>,
        conn: &Arc<Connection>,
        id: &str,
        asked: LiveQuery,
        opened: impl FnOnce(),
    ) -> Result<()> {
        if id.is_empty() || id.len() > 64 {
            return Err(
                Error::invalid("A live query needs an id, 64 characters at most.")
                    .code("bad_request"),
            );
        }
        let who = conn.who();
        visible::heard_table(&realtime.app.catalog(), &asked.table, &who)?;
        Self::close(realtime, conn, id);
        if held(&conn.queries).len() >= realtime.limits.queries {
            return Err(Error::forbidden(format!(
                "One connection can hold {} live queries at most.",
                realtime.limits.queries
            ))
            .code("capacity"));
        }
        let (key, place) = (group_key(&asked, &who), (conn.id.clone(), id.to_owned()));
        held(&conn.queries).insert(id.to_owned(), asked.clone());
        let group = {
            let mut groups = held(&realtime.live.groups);
            let group = groups.entry(key.clone()).or_insert_with(|| {
                let mut ctx = who.ctx.clone();
                (ctx.method, ctx.path) = ("GET".into(), format!("/rest/v1/{}", asked.table));
                let group = Arc::new(QueryGroup {
                    asked,
                    ctx,
                    holders: Mutex::default(),
                    changes: AtomicU64::new(0),
                    wake: Notify::new(),
                });
                tokio::spawn(Self::follow(realtime.clone(), key.clone(), group.clone()));
                group
            });
            // here before the first reading, so that no change falls between
            held(&group.holders).insert(
                place.clone(),
                QueryHolder {
                    conn: conn.clone(),
                    last: None,
                },
            );
            group.clone()
        };
        let before = group.changes.load(Ordering::Acquire);
        let body = match realtime.live.evaluate(&realtime.app, &group).await {
            Ok(body) => body,
            Err(error) => {
                Self::close(realtime, conn, id);
                return Err(error);
            }
        };
        opened();
        conn.send(&result_frame(id, &body).into());
        if let Some(holder) = held(&group.holders).get_mut(&place) {
            holder.last = Some(sha256(&body));
        }
        if group.changes.load(Ordering::Acquire) != before {
            group.wake.notify_one();
        }
        if conn.closed.is_cancelled() {
            Self::close(realtime, conn, id);
        }
        Ok(())
    }

    /// Closes one. The last holder of a group takes the group along.
    pub fn close(realtime: &Realtime, conn: &Connection, id: &str) {
        if held(&conn.queries).remove(id).is_none() {
            return;
        }
        let place = (conn.id.clone(), id.to_owned());
        held(&realtime.live.groups).retain(|_, group| {
            let mut holders = held(&group.holders);
            if holders.remove(&place).is_none() || !holders.is_empty() {
                return true;
            }
            group.wake.notify_one(); // its reader ends
            false
        });
    }

    /// Closes everything a connection holds.
    pub fn close_all(realtime: &Realtime, conn: &Connection) {
        let ids: Vec<String> = held(&conn.queries).keys().cloned().collect();
        for id in ids {
            Self::close(realtime, conn, &id);
        }
    }

    /// Someone else is on the connection now: what it holds is asked again as them.
    pub async fn ask_again(realtime: &Arc<Realtime>, conn: &Arc<Connection>) {
        let all: Vec<(String, LiveQuery)> = held(&conn.queries)
            .iter()
            .map(|(id, asked)| (id.clone(), asked.clone()))
            .collect();
        for (id, asked) in all {
            if let Err(error) = Self::open(realtime, conn, &id, asked, || ()).await {
                Self::close(realtime, conn, &id);
                conn.say(json!({"type": "query_closed", "id": id, "reason": error.message}));
            }
        }
    }
}
