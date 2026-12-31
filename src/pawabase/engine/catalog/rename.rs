//! A policy after columns it looks at got other names.

use std::collections::BTreeMap;

use serde_json::{Value, json};

/// Columns by the name they had. All change at once: two may take each other's names.
pub type Renames = BTreeMap<String, String>;

/// Writes the new names into a policy.
pub fn rename_in_policy(value: &mut Value, renames: &Renames) {
    match value {
        Value::String(s) if s == "owner" => {
            if let Some(new) = renames.get("owner_id") {
                *value = json!({"owner": new});
            }
        }
        Value::String(s) => {
            if let Some(path) = s.strip_prefix("$record.") {
                let (field, inside) = path.split_at(path.find('.').unwrap_or(path.len()));
                if let Some(new) = renames.get(field) {
                    *s = format!("$record.{new}{inside}");
                }
            }
        }
        Value::Array(list) => list.iter_mut().for_each(|v| rename_in_policy(v, renames)),
        Value::Object(map) => {
            for (key, v) in map {
                match key.as_str() {
                    "owner" | "org" => {
                        let usual = if key == "owner" { "owner_id" } else { "org_id" };
                        if let Some(new) = renames.get(v.as_str().unwrap_or(usual)) {
                            *v = json!(new);
                        }
                    }
                    "all" | "any" | "not" => rename_in_policy(v, renames),
                    // a value here may be the word "owner"
                    _ => match v {
                        Value::Array(sides) => {
                            for side in sides {
                                if side.as_str().is_some_and(|s| s.starts_with('$')) {
                                    rename_in_policy(side, renames);
                                }
                            }
                        }
                        side => {
                            if side.as_str().is_some_and(|s| s.starts_with('$')) {
                                rename_in_policy(side, renames);
                            }
                        }
                    },
                }
            }
        }
        _ => {}
    }
}
