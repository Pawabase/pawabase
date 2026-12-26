//! Changes to tables, on the channel `resource:<table>`: heard by whoever the table's own policies let read the row.
//!
//! The policy is asked about the row as it is in the event, in memory, for each listener.

use kernel::{App, Error, Result, catalog::{Catalog, Operation, Table}, events::Event, policy::{Cond, Params, Where, ident}};
use serde_json::{Map, Value, json};
use crate::{Realtime, history::Message, who::Who};

pub const PREFIX: &str = "resource:";
/// How far back the history of a table's changes looks.
const FAR: i64 = 5_000;

fn rule(table: &Table) -> Option<&Cond> { table.rules.of(Operation::List).or_else(|| table.rules.of(Operation::Get)) }

/// The table behind a channel, if its changes are told and this caller could ever see one.
pub fn table<'a>(catalog: &'a Catalog, name: &str, who: &Who) -> Result<&'a Table> {
    let table = catalog.table(name)?;
    if !table.settings.events { return Err(Error::invalid(format!("Changes to \"{name}\" are not told. Turn on events for the table.")).code("bad_request")); }
    if !who.service() && ask(catalog, table, who, &who.policy(), "r", &mut Params::default()) == Where::None { return Err(Error::forbidden(format!("You may not read \"{name}\"."))); }
    Ok(table)
}
fn ask(catalog: &Catalog, table: &Table, who: &Who, ctx: &Value, alias: &str, params: &mut Params) -> Where {
    if who.service() { return Where::All; }
    let Some(cond) = rule(table) else { return Where::None };
    cond.to_sql(ctx, &catalog.policies, table, alias, params).unwrap_or_else(|error| { tracing::warn!(table = table.name, %error, "a table's policy could not be decided"); Where::None })
}

fn public(table: &Table, record: &Map<String, Value>) -> Value { Value::Object(record.iter().filter(|(name, _)| !table.settings.hidden.contains(name)).map(|(k, v)| (k.clone(), v.clone())).collect()) }
fn message(table: &str, change: &str, event: &Event, record: Value) -> Message {
    Message { kind: "message", id: event.id.clone(), channel: format!("{PREFIX}{table}"), event: change.into(), payload: json!({"resource": table, "change": change, "record": record}), from: Some("server".into()), sent_at: event.created_at, seq: None }
}

/// One event, to those who may see it.
pub fn tell(rt: &Realtime, event: &Event) {
    let Some((name, change @ ("created" | "updated" | "deleted"))) = event.kind.rsplit_once('.') else { return };
    let catalog = rt.app.catalog();
    let Some(table) = catalog.tables.get(name).filter(|t| t.exposed && t.settings.events) else { return };
    let Some(record) = event.data.get("record").and_then(Value::as_object) else { return };
    rt.live.changed(name);
    let listeners = rt.hub.listeners(&format!("{PREFIX}{name}"));
    if listeners.is_empty() { rt.hub.saw(&format!("{PREFIX}{name}"), change, 0, 0); return; }

    let cond = rule(table);
    // what the policy looks at, and not a copy of the whole row for each listener
    let about = match cond.map(|c| c.fields(&catalog.policies)).transpose() {
        Ok(fields) => Value::Object(fields.unwrap_or_default().into_iter().filter_map(|f| record.get(&f).map(|v| (f, v.clone()))).collect()),
        Err(error) => { tracing::warn!(table = name, %error, "a table's policy cannot be decided"); return }
    };
    let now = json!(chrono::Utc::now().to_rfc3339());
    let (mut whole, mut shown, mut sent, mut lost) = (None, None, 0, 0);
    let mut count = |ok: bool| if ok { sent += 1 } else { lost += 1 };
    for conn in listeners {
        let who = conn.who();
        if who.service() { count(conn.send(whole.get_or_insert_with(|| message(name, change, event, Value::Object(record.clone())).frame()))); continue; }
        let mut ctx = who.policy();
        (ctx["now"], ctx["record"]) = (now.clone(), about.clone());
        if cond.is_some_and(|c| c.evaluate(&ctx, &catalog.policies).unwrap_or(false)) { count(conn.send(shown.get_or_insert_with(|| message(name, change, event, public(table, record)).frame()))); }
    }
    rt.hub.saw(&format!("{PREFIX}{name}"), change, sent, lost);
}
/// Some changes were missed: whoever listens is told to read again, instead of believing nothing happened.
pub fn missed(rt: &Realtime) {
    for (channel, ..) in rt.hub.busy() {
        let Some(table) = channel.strip_prefix(PREFIX) else { continue };
        rt.hub.deliver(&channel, &Message::new(&channel, "read_again", json!({"resource": table, "change": "read_again"}), Some("server".into())).frame());
    }
    rt.live.all_changed();
}

/// The last changes a caller may see. The row must be theirs to see as it was and as it is now: history brings back no access that was taken away.
pub async fn history(app: &App, name: &str, who: &Who, limit: i64) -> Result<Vec<Message>> {
    let catalog = app.catalog();
    let table = table(&catalog, name, who)?;
    let (mut params, ctx) = (Params::default(), who.policy());
    let kinds = params.list(["created", "updated", "deleted"].iter().map(|c| format!("{name}.{c}")).collect());
    let deleted = params.text(format!("{name}.deleted"));
    let (then, now) = (ask(&catalog, table, who, &ctx, "r", &mut params), ask(&catalog, table, who, &ctx, "c", &mut params));
    let text = |w: &Where| match w { Where::All => "true".to_owned(), Where::None => "false".to_owned(), Where::If(sql) => sql.clone() };
    let still = match &table.primary_key {
        _ if who.service() => "true".to_owned(),
        Some(key) => format!("(e.type = {deleted} OR EXISTS (SELECT 1 FROM public.{} c WHERE c.{key} = r.{key} AND {}))", ident(name), text(&now), key = ident(key)),
        None => "false".to_owned(),
    };
    // every value is used in the text, or Postgres would not know its type
    let sql = format!("SELECT e.id, e.type, e.data->'record', e.created_at FROM (SELECT * FROM pb.events WHERE type = ANY({kinds}) ORDER BY seq DESC LIMIT {FAR}) e,
        LATERAL jsonb_populate_record(null::public.{}, e.data->'record') r WHERE {deleted} IS NOT NULL AND {} AND {still} ORDER BY e.seq DESC LIMIT {}", ident(name), text(&then), limit.clamp(1, 1_000));
    let client = app.db().await?;
    let mut found: Vec<Message> = client.query(&client.prepare_cached(&sql).await?, &params.refs()).await?.iter().filter_map(|r| {
        let event = Event { id: r.get(0), kind: r.get(1), data: Value::Null, actor: None, depth: 0, created_at: r.get(3) };
        let record: Value = r.get(2);
        let record = if who.service() { record } else { public(table, record.as_object()?) };
        Some(message(name, event.kind.rsplit_once('.')?.1, &event, record))
    }).collect();
    found.reverse();
    Ok(found)
}

#[cfg(test)]
mod tests {
    use kernel::{Ctx, Credential, testing};
    use crate::{MIGRATIONS, Limits, conn::Conn, start, who::Who};
    #[tokio::test]
    async fn listeners_are_told_when_changes_were_missed() {
        let app = testing::app("rt_missed", &[MIGRATIONS]).await;
        let (rt, limits) = (start(&app, Limits::default()).await.unwrap(), Limits::default());
        let who = Who::new(&app, Ctx { credential: Credential::Secret { id: "x".into() }, ..Default::default() }, &Default::default(), &"/".parse().unwrap());
        let (conn, mut queue) = Conn::new(who, &limits);
        rt.hub.admit(&conn, &limits).unwrap();
        for channel in ["resource:notes", "chat"] { rt.hub.join(&conn, channel, false, &limits).unwrap(); }
        super::missed(&rt);
        let told: serde_json::Value = serde_json::from_str(&queue.next().await.unwrap()).unwrap();
        assert_eq!((&told["channel"], &told["event"]), (&"resource:notes".into(), &"read_again".into()));
        conn.close(1000, "");
        assert!(queue.next().await.is_none(), "other channels missed nothing");
    }
}
