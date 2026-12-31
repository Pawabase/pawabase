//! Reading a definition from the database.

use crate::engine::catalog::{Operation, Rule, Table};
use serde_json::{Map, Value, json};

use crate::studio::policies::translate;
use crate::studio::request::text;
use crate::studio::tables::shape::types::{TIMES, id_type, plain, read, stored};

/// A table as Studio shows it: what the database says, with what was written about it beside that.
///
/// `kept` is what Studio wrote when the table was last saved. It is believed only where the database still agrees: a column that has another type now is
/// described from the column, and a policy that was changed elsewhere is shown as it is.
pub fn define(table: &Table, kept: Option<&Value>) -> Value {
    let none = json!({});
    let written = kept.unwrap_or(&none);
    let key = table.primary_key.clone().unwrap_or_else(|| "id".into());
    let has = |n: &str| table.column(n).is_some();
    let timestamps =
        written["timestamps"].as_bool().unwrap_or(true) && TIMES.iter().all(|n| has(n));
    let old = |name: &str| {
        written["fields"].as_array().and_then(|l| l.iter().find(|f| f["name"] == name)).cloned()
    };
    let mut fields: Vec<Value> = table
        .columns
        .iter()
        .filter(|column| {
            column.name != key
                && !(timestamps && TIMES.contains(&column.name.as_str()))
                && !column.generated
        })
        .map(|column| {
            // what was written stands while the column is still of that type
            let known = old(&column.name).filter(|f| stored(f).is_ok_and(|t| t == column.ty));
            let mine = known.is_some();
            let mut f = known.unwrap_or_else(|| read(column));
            let map = f.as_object_mut().expect("a field");
            if column.unique {
                map.insert("unique".into(), json!(true));
            } else {
                map.remove("unique");
            }
            if column.nullable {
                map.remove("required");
            } else if column.default.is_none() || mine && map.get("required") == Some(&json!(true))
            {
                map.insert("required".into(), json!(true));
            }
            match column.default.as_deref().and_then(plain) {
                Some(v) => {
                    map.insert("default".into(), v);
                }
                None => {
                    map.remove("default");
                }
            }
            if let Some(comment) = &column.comment
                && !mine
            {
                map.insert("description".into(), json!(comment));
            }
            if table.settings.hidden.contains(&column.name) {
                map.insert("write_only".into(), json!(true));
            } else {
                map.remove("write_only");
            }
            if table.settings.readonly.contains(&column.name) {
                map.insert("read_only".into(), json!(true));
            } else {
                map.remove("read_only");
            }
            f
        })
        .collect();
    // in the order they were put in
    if let Some(order) = written["fields"].as_array() {
        let at =
            |f: &Value| order.iter().position(|o| o["name"] == f["name"]).unwrap_or(usize::MAX);
        fields.sort_by_key(at);
    }
    let owner = table.settings.owner_field.clone();
    let mut operations = Map::new();
    for op in Operation::ALL {
        let name = json!(op).as_str().unwrap_or_default().to_owned();
        if let Some(Rule::Policy(now)) = table.settings.operations.get(&op) {
            let was = written["operations"][&name]
                .get("policy")
                .filter(|p| translate(p, owner.as_deref()).ok().as_ref() == Some(now))
                .cloned();
            let search = if op == Operation::List && !table.settings.search.is_empty() {
                json!({"fields": table.settings.search})
            } else {
                Value::Null
            };
            operations.insert(name, json!({"enabled": true, "policy": was.unwrap_or_else(|| now.clone()), "search": search}));
        }
    }
    let mut relations: Vec<Value> = written["relations"]
        .as_array()
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter(|r| r["type"] != "belongs_to" || has(text(r, "field")))
        .collect();
    for l in &table.links {
        if let Some(known) = relations.iter_mut().find(|r| r["field"] == l.column.as_str()) {
            // the other table may have another name by now
            known["resource"] = json!(l.table);
        } else {
            relations.push(json!({
                "name": l.column.strip_suffix("_id").unwrap_or(&l.table),
                "type": "belongs_to",
                "field": l.column,
                "resource": l.table
            }));
        }
    }
    let or = |name: &str, other: Value| {
        written.get(name).filter(|v| !v.is_null()).cloned().unwrap_or(other)
    };
    json!({
        "id": or("id", json!(table.name)),
        "name": table.name,
        "description": or("description", json!("")),
        "table": table.name,
        "primary_key": key,
        "id_type": id_type(table, &key),
        "operations": operations,
        "relations": relations,
        "transformer": written["transformer"],
        "cache_ttl": or("cache_ttl", json!(0)),
        "rate_limit": or("rate_limit", json!({})),
        "events": written["events"].as_bool().unwrap_or(table.settings.events),
        "realtime": written["realtime"].as_bool().unwrap_or(false) && table.settings.events,
        "capture": or("capture", json!(false)),
        "timestamps": timestamps,
        "owner_field": owner,
        "indexes": or("indexes", json!([])),
        "tags": or("tags", json!([])),
        "fields": fields,
        // rules that let nobody in until they are changed, and why
        "problems": table.problems,
        // its rows cannot be told apart, so none can be opened by itself
        "keyless": table.primary_key.is_none(),
        "created_at": written["created_at"],
        "updated_at": written["updated_at"]
    })
}
