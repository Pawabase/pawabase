//! Policies as Studio writes them, and as the data API reads them. Studio has a few short words more: `owner`, `org`, `mfa`, `deny`, `role:editor`.
//!
//! The words are translated when they are saved. The server never sees them, so a rule cannot mean one thing to Studio and another to the API.

use kernel::{Error, Result};
use serde_json::{Map, Value, json};

/// A policy in the server's words. `owner` is the table's own field for whose a record is; the word `owner` alone means that one.
///
/// Nothing at all means "signed in", which is what the pages show for an empty rule. A word with a scope is refused: keys have none here.
pub fn translate(policy: &Value, owner: Option<&str>) -> Result<Value> {
    Ok(match policy {
        Value::Null => json!("authenticated"),
        Value::Array(all) => {
            json!({"all": all.iter().map(|p| translate(p, owner)).collect::<Result<Vec<_>>>()?})
        }
        Value::Object(map) => {
            let mut out = Map::new();
            for (key, value) in map {
                out.insert(
                    key.clone(),
                    match (key.as_str(), value) {
                        ("all" | "any", Value::Array(list)) => json!(
                            list.iter()
                                .map(|p| translate(p, owner))
                                .collect::<Result<Vec<_>>>()?
                        ),
                        ("not", v) => translate(v, owner)?,
                        ("policy", Value::String(_)) => return translate(value, owner),
                        ("owner", Value::Bool(true)) => json!(owner.unwrap_or("owner_id")),
                        (_, v) => v.clone(),
                    },
                );
            }
            Value::Object(out)
        }
        Value::String(word) => match word.as_str() {
            "owner" => json!({"owner": owner.unwrap_or("owner_id")}),
            "org" => json!({"org": "org_id"}),
            "mfa" => json!({"aal": "aal2"}),
            "deny" => json!(false),
            "anonymous" => json!({"authenticated": false}),
            _ => match word.split_once(':') {
                Some((
                    kind @ ("role" | "permission" | "owner" | "org" | "org_role" | "org_permission"
                    | "team" | "kind"),
                    what,
                )) if !what.is_empty() => json!({kind: what}),
                Some(("scope", _)) => {
                    return Err(Error::invalid(
                        "Keys have no scopes here: use a role, a permission or a named policy.",
                    ));
                }
                _ => policy.clone(),
            },
        },
        other => other.clone(),
    })
}
