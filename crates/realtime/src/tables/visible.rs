//! Which tables are told about, to whom, and what of a row is shown.

use kernel::{
    Error, Result,
    catalog::{Catalog, Operation, Table},
    events::Event,
    policy::{Cond, Params, Where},
};
use serde_json::{Map, Value, json};

use crate::{channels::message::Message, connections::identity::Identity};

/// A table's channel is this and its name.
pub const TABLE_CHANNEL_PREFIX: &str = "resource:";

/// The policy that decides who hears of a row: that for listing, else that for reading one.
pub(crate) fn read_condition(table: &Table) -> Option<&Cond> {
    table
        .rules
        .of(Operation::List)
        .or_else(|| table.rules.of(Operation::Get))
}

/// The table behind a channel, if its changes are told and this caller could ever see one.
pub fn heard_table<'a>(catalog: &'a Catalog, name: &str, who: &Identity) -> Result<&'a Table> {
    let table = catalog.table(name)?;
    if !table.settings.events {
        return Err(Error::invalid(format!(
            "Changes to \"{name}\" are not told. Turn on events for the table."
        ))
        .code("bad_request"));
    }
    if !who.service()
        && read_where(
            catalog,
            table,
            who,
            &who.policy(),
            "r",
            &mut Params::default(),
        ) == Where::None
    {
        return Err(Error::forbidden(format!("You may not read \"{name}\".")));
    }
    Ok(table)
}

/// That policy as SQL, for the rows of `alias`. One that cannot be decided lets nobody read.
pub(crate) fn read_where(
    catalog: &Catalog,
    table: &Table,
    who: &Identity,
    ctx: &Value,
    alias: &str,
    params: &mut Params,
) -> Where {
    if who.service() {
        return Where::All;
    }
    let Some(cond) = read_condition(table) else {
        return Where::None;
    };
    cond.to_sql(ctx, &catalog.policies, table, alias, params)
        .unwrap_or_else(|error| {
            tracing::warn!(table = table.name, %error, "a table's policy could not be decided");
            Where::None
        })
}

/// A row without the fields the table hides from everyone but servers.
pub(crate) fn without_hidden(table: &Table, record: &Map<String, Value>) -> Value {
    Value::Object(
        record
            .iter()
            .filter(|(name, _)| !table.settings.hidden.contains(name))
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect(),
    )
}

/// A change as a message on the table's channel.
pub(crate) fn change_message(table: &str, change: &str, event: &Event, record: Value) -> Message {
    Message {
        kind: "message",
        id: event.id.clone(),
        channel: format!("{TABLE_CHANNEL_PREFIX}{table}"),
        event: change.into(),
        payload: json!({"resource": table, "change": change, "record": record}),
        from: Some("server".into()),
        sent_at: event.created_at,
        seq: None,
    }
}
