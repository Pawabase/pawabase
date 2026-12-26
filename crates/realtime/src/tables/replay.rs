//! The last changes to a table, for a caller who was not listening.

use kernel::{
    App, Result,
    events::Event,
    policy::{Params, Where, ident},
};
use serde_json::Value;

use crate::{
    channels::message::Message,
    connections::identity::Identity,
    tables::visible::{change_message, heard_table, read_where, without_hidden},
};

/// How far back the history of a table's changes looks, in events.
const EVENTS_LOOKED_AT: i64 = 5_000;

/// The last changes a caller may see. The row must be theirs to see as it was and as it is now:
/// history brings back no access that was taken away.
pub async fn read_changes(
    app: &App,
    name: &str,
    who: &Identity,
    limit: i64,
) -> Result<Vec<Message>> {
    let catalog = app.catalog();
    let table = heard_table(&catalog, name, who)?;
    let (mut params, ctx) = (Params::default(), who.policy());
    let kinds = params.list(
        ["created", "updated", "deleted"]
            .iter()
            .map(|c| format!("{name}.{c}"))
            .collect(),
    );
    let deleted = params.text(format!("{name}.deleted"));
    let (then, now) = (
        read_where(&catalog, table, who, &ctx, "r", &mut params),
        read_where(&catalog, table, who, &ctx, "c", &mut params),
    );
    let text = |w: &Where| match w {
        Where::All => "true".to_owned(),
        Where::None => "false".to_owned(),
        Where::If(sql) => sql.clone(),
    };
    let still = match &table.primary_key {
        _ if who.service() => "true".to_owned(),
        Some(key) => format!(
            "(e.type = {deleted} OR EXISTS (SELECT 1 FROM public.{} c WHERE \
             c.{key} = r.{key} AND {}))",
            ident(name),
            text(&now),
            key = ident(key)
        ),
        None => "false".to_owned(),
    };
    // every value is used in the text, or Postgres would not know its type
    let sql = format!(
        "SELECT e.id, e.type, e.data->'record', e.created_at FROM \
         (SELECT * FROM pb.events WHERE type = ANY({kinds}) ORDER BY seq \
         DESC LIMIT {EVENTS_LOOKED_AT}) e,
        LATERAL jsonb_populate_record(null::public.{}, \
         e.data->'record') r WHERE {deleted} IS NOT NULL AND {} AND \
         {still} ORDER BY e.seq DESC LIMIT {}",
        ident(name),
        text(&then),
        limit.clamp(1, 1_000)
    );
    let client = app.db().await?;
    let mut found: Vec<Message> = client
        .query(&client.prepare_cached(&sql).await?, &params.refs())
        .await?
        .iter()
        .filter_map(|r| {
            let event = Event {
                id: r.get(0),
                kind: r.get(1),
                data: Value::Null,
                actor: None,
                depth: 0,
                created_at: r.get(3),
            };
            let record: Value = r.get(2);
            let record = if who.service() {
                record
            } else {
                without_hidden(table, record.as_object()?)
            };
            Some(change_message(
                name,
                event.kind.rsplit_once('.')?.1,
                &event,
                record,
            ))
        })
        .collect();
    found.reverse();
    Ok(found)
}
