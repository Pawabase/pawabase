//! Checking a definition somebody sent.

use std::collections::HashSet;

use crate::engine::{Error, Result};
use serde_json::{Value, json};

use crate::studio::request::text;
use crate::studio::tables::shape::check_name;
use crate::studio::tables::shape::types::{TIMES, stored};

/// A definition someone sent, completed and checked.
///
/// The key and the timestamps are taken out of the list of fields: they come with every table and are not described there. The owner's column is put in when
/// it is missing. Two fields with one name, a name Postgres would not take, or a type there is none of, are refused here, before any SQL is made.
pub fn complete(mut definition: Value, name: &str, there: bool) -> Result<Value> {
    if !definition.is_object() {
        return Err(Error::invalid("A table is described by an object."));
    }
    let fits = name.len() <= 63
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    // one made elsewhere keeps the name it has
    if !(fits || there) || name == "batch" || name == "manage" {
        return Err(Error::invalid(format!(
            "\"{name}\" cannot be a table's name: use small letters, \
             digits and _, and start with a letter."
        )));
    }
    definition["name"] = json!(name);
    definition["table"] = json!(name);
    for (key, usual) in [
        ("primary_key", json!("id")),
        ("id_type", json!("ulid")),
        ("fields", json!([])),
        ("operations", json!({})),
        ("relations", json!([])),
        ("indexes", json!([])),
        ("timestamps", json!(true)),
        ("events", json!(true)),
        ("realtime", json!(false)),
        ("description", json!("")),
    ] {
        if definition.get(key).is_none_or(Value::is_null) {
            definition[key] = usual;
        }
    }
    if !["ulid", "uuid", "integer"].contains(&text(&definition, "id_type")) {
        return Err(Error::invalid("An id is a ulid, a uuid or an integer."));
    }
    let key = text(&definition, "primary_key").to_owned();
    let times = definition["timestamps"] == true;
    let owner = definition["owner_field"].as_str().map(str::to_owned).filter(|o| !o.is_empty());
    let fields = definition["fields"]
        .as_array_mut()
        .ok_or_else(|| Error::invalid("\"fields\" is a list."))?;
    fields.retain(|entry| {
        entry["name"] != key.as_str() && !(times && TIMES.iter().any(|t| entry["name"] == *t))
    });
    // whose a record is, is a column like any other
    if let Some(owner) = &owner
        && *owner != key
        && !fields.iter().any(|entry| entry["name"] == owner.as_str())
    {
        fields.push(json!({"name": owner, "type": "string"}));
    }
    let mut seen = HashSet::from([key.clone()]);
    if times {
        seen.extend(TIMES.map(str::to_owned));
    }
    for entry in fields.iter() {
        let n = text(entry, "name");
        check_name(n)?;
        if !seen.insert(n.to_owned()) {
            return Err(Error::invalid(format!("There are two columns called \"{n}\".")));
        }
        stored(entry)?;
    }
    check_name(&key)?;
    definition["owner_field"] = json!(owner);
    Ok(definition)
}

/// The fields of a definition. None when it has no list of them.
pub fn fields(definition: &Value) -> &[Value] {
    definition["fields"].as_array().map_or(&[], Vec::as_slice)
}
/// One of them, by its name.
pub fn field<'a>(definition: &'a Value, name: &str) -> Option<&'a Value> {
    fields(definition).iter().find(|entry| entry["name"] == name)
}
