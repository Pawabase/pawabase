//! Closes connections that are over, checks channels again, and tidies old messages away.

use std::sync::{Arc, Weak};

use chrono::Utc;

use crate::engine::{App, Result};
use crate::realtime::{channels::history, connections::close_codes, locks::held, state::Realtime};

/// Closes connections whose token ran out or was taken back, and checks channels again after the
/// project's keys or policies changed.
///
/// Keys and policies are only asked about again when they are other ones than in the last round.
/// A quiet server does almost nothing here.
pub(crate) async fn sweep_forever(realtime: Weak<Realtime>) {
    let Some(first) = realtime.upgrade() else {
        return;
    };
    let every = first.limits.sweep;
    let (mut keys, mut catalog) = (first.app.keys(), first.app.catalog());
    drop(first);
    loop {
        tokio::time::sleep(every).await;
        let Some(realtime) = realtime.upgrade() else {
            return;
        };
        let (new_keys, new_catalog, now) =
            (realtime.app.keys(), realtime.app.catalog(), Utc::now().timestamp());
        let (ask, check) = (!Arc::ptr_eq(&keys, &new_keys), !Arc::ptr_eq(&catalog, &new_catalog));
        (keys, catalog) = (new_keys, new_catalog);
        for conn in realtime.hub.all() {
            let who = conn.who();
            if who.until.is_some_and(|until| until < now) {
                conn.close(close_codes::TOKEN, "the access token ran out");
                continue;
            }
            if ask {
                if let Err(error) = who.token_good(&realtime.app) {
                    conn.close(close_codes::TOKEN, error.message);
                    continue;
                }
                if !who.key_good(&realtime.app) {
                    conn.close(close_codes::NO_KEY, "the API key was taken back");
                    continue;
                }
            }
            if check {
                realtime.check_channels(&conn);
            }
        }
    }
}

/// Deletes messages past their time.
pub(crate) async fn tidy(app: Arc<App>) -> Result<()> {
    let Some(realtime) = app.shared::<Realtime>() else {
        return Ok(());
    };
    let kept: Vec<(String, i32)> = held(&realtime.kept).drain().collect();
    Ok(history::tidy(&app, &kept).await?)
}
