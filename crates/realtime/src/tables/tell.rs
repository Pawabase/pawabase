//! Tells one event to those who may see it.
//!
//! The policy is asked about the row as it is in the event, in memory, for each listener. So a
//! thousand listeners cost no query.

use kernel::events::Event;
use serde_json::{Value, json};

use crate::{
    channels::message::Message,
    state::Realtime,
    tables::visible::{TABLE_CHANNEL_PREFIX, change_message, read_condition, without_hidden},
};

/// One event, to those who may see it.
///
/// Servers get the whole row, everyone else the row without hidden fields. Each of the two is
/// made into text once, and only when someone wants it.
pub fn tell_change(realtime: &Realtime, event: &Event) {
    let Some((name, change @ ("created" | "updated" | "deleted"))) = event.kind.rsplit_once('.')
    else {
        return;
    };
    let catalog = realtime.app.catalog();
    let Some(table) = catalog
        .tables
        .get(name)
        .filter(|t| t.exposed && t.settings.events)
    else {
        return;
    };
    let Some(record) = event.data.get("record").and_then(Value::as_object) else {
        return;
    };
    realtime.live.changed(name);
    let listeners = realtime
        .hub
        .listeners(&format!("{TABLE_CHANNEL_PREFIX}{name}"));
    if listeners.is_empty() {
        realtime
            .hub
            .saw(&format!("{TABLE_CHANNEL_PREFIX}{name}"), change, 0, 0);
        return;
    }

    let cond = read_condition(table);
    // what the policy looks at, and not a copy of the whole row for each listener
    let about = match cond.map(|c| c.fields(&catalog.policies)).transpose() {
        Ok(fields) => Value::Object(
            fields
                .unwrap_or_default()
                .into_iter()
                .filter_map(|f| record.get(&f).map(|v| (f, v.clone())))
                .collect(),
        ),
        Err(error) => {
            tracing::warn!(table = name, %error, "a table's policy cannot be decided");
            return;
        }
    };
    let now = json!(chrono::Utc::now().to_rfc3339());
    let (mut whole, mut shown, mut sent, mut lost) = (None, None, 0, 0);
    let mut count = |ok: bool| if ok { sent += 1 } else { lost += 1 };
    for conn in listeners {
        let who = conn.who();
        if who.service() {
            count(conn.send(whole.get_or_insert_with(|| {
                change_message(name, change, event, Value::Object(record.clone())).frame()
            })));
            continue;
        }
        let mut ctx = who.policy();
        (ctx["now"], ctx["record"]) = (now.clone(), about.clone());
        if cond.is_some_and(|c| c.evaluate(&ctx, &catalog.policies).unwrap_or(false)) {
            count(conn.send(shown.get_or_insert_with(|| {
                change_message(name, change, event, without_hidden(table, record)).frame()
            })));
        }
    }
    realtime
        .hub
        .saw(&format!("{TABLE_CHANNEL_PREFIX}{name}"), change, sent, lost);
}

/// Some changes were missed: whoever listens is told to read again, instead of believing
/// nothing happened.
pub fn tell_missed(realtime: &Realtime) {
    for (channel, ..) in realtime.hub.busy() {
        let Some(table) = channel.strip_prefix(TABLE_CHANNEL_PREFIX) else {
            continue;
        };
        realtime.hub.deliver(
            &channel,
            &Message::new(
                &channel,
                "read_again",
                json!({"resource": table, "change": "read_again"}),
                Some("server".into()),
            )
            .frame(),
        );
    }
    realtime.live.all_changed();
}

#[cfg(test)]
mod tests {
    use crate::connections::identity::Identity;
    use kernel::{Credential, Ctx, testing};

    use super::*;
    use crate::{MIGRATIONS, connections::connection::Connection, limits::Limits, start};

    #[tokio::test]
    async fn listeners_are_told_when_changes_were_missed() {
        let app = testing::app("rt_missed", &[MIGRATIONS]).await;
        let (realtime, limits) = (
            start(&app, Limits::default()).await.unwrap(),
            Limits::default(),
        );
        let who = Identity::new(
            &app,
            Ctx {
                credential: Credential::Secret { id: "x".into() },
                ..Default::default()
            },
            &Default::default(),
            &"/".parse().unwrap(),
        );
        let (conn, mut queue) = Connection::new(who, &limits);
        realtime.hub.admit(&conn, &limits).unwrap();
        for channel in ["resource:notes", "chat"] {
            realtime.hub.join(&conn, channel, false, &limits).unwrap();
        }
        tell_missed(&realtime);
        let told: serde_json::Value = serde_json::from_str(&queue.next().await.unwrap()).unwrap();
        assert_eq!(
            (&told["channel"], &told["event"]),
            (&"resource:notes".into(), &"read_again".into())
        );
        conn.close(1000, "");
        assert!(
            queue.next().await.is_none(),
            "other channels missed nothing"
        );
    }
}
