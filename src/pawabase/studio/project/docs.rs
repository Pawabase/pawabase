//! The reference of the project's API, for the people who write programs against it.

use std::collections::HashSet;

use crate::engine::Result;
use serde_json::{Value, json};

use crate::studio::answer::{later, nothing};
use crate::studio::client::Studio;

/// The languages its examples can be in.
const LANGUAGES: [&str; 6] = ["js-sdk", "curl", "javascript", "python", "go", "php"];

/// `/studio/api/platform/api-docs…`: what the reference says beside the addresses, and the reference itself.
///
/// The addresses come from the data API's own OpenAPI document. Tables that were hidden are left out of it here, which hides them from a reader only: who may
/// reach a table is a policy's to say. Publishing it for anyone is not in this server, and is refused.
pub async fn docs(studio: &Studio, method: &str, rest: &[&str], body: Value) -> Result<Value> {
    let kept = studio.kept_one("page", "api-docs").await?.unwrap_or_else(|| json!({}));
    let or = |name: &str, usual: Value| {
        kept.get(name).cloned().filter(|value| !value.is_null()).unwrap_or(usual)
    };
    let options = json!({
        "title": or("title", "".into()),
        "intro": or("intro", "".into()),
        "sections": or("sections", json!(["tables"])),
        "hidden": or("hidden", json!([])),
        "notes": or("notes", json!({})),
        "default_language": or("default_language", "js-sdk".into()),
        "try_it": or("try_it", true.into()),
        "support": or("support", "".into())
    });
    Ok(match (method, rest) {
        ("GET", []) => {
            let mut tables: Vec<String> = studio.app.catalog().tables.keys().cloned().collect();
            tables.sort();
            json!({
                "published": false,
                "protected": false,
                "options": options,
                "sections": ["tables"],
                "outline": {"tables": tables},
                "languages": LANGUAGES
            })
        }
        ("PUT" | "PATCH" | "POST", []) => {
            if body["published"] == true
                || body["password"].as_str().is_some_and(|password| !password.is_empty())
            {
                return Err(later("Publishing the API reference"));
            }
            let mut kept = kept;
            if let (Some(kept), Some(new)) =
                (kept.as_object_mut(), body.get("options").unwrap_or(&body).as_object())
            {
                for (key, value) in new {
                    kept.insert(key.clone(), value.clone());
                }
            }
            studio.keep("page", "api-docs", &kept).await?;
            json!({"ok": true})
        }
        ("GET", ["reference"]) => {
            let mut document = studio.get("/rest/v1/manage/openapi").await?;
            let hidden: HashSet<&str> = options["hidden"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .collect();
            // a table nobody has opened yet is nobody's business
            let catalog = studio.app.catalog();
            let closed = |name: &str| {
                catalog.tables.get(name).is_some_and(|t| t.settings.operations.is_empty())
            };
            let unseen = |name: &str| hidden.contains(name) || closed(name);
            if let Some(schemas) = document["components"]["schemas"].as_object_mut() {
                schemas.retain(|name, _| !unseen(name.strip_suffix("_input").unwrap_or(name)));
            }
            if let Some(paths) = document["paths"].as_object_mut() {
                paths.retain(|path, _| !path.split('/').nth(3).is_some_and(unseen));
                for (path, methods) in paths {
                    let table = path.split('/').nth(3).unwrap_or("data").to_owned();
                    for (_, operation) in methods
                        .as_object_mut()
                        .into_iter()
                        .flatten()
                        .filter(|(_, operation)| operation.is_object())
                    {
                        operation["x-pawabase-kind"] = "tables".into();
                        if !operation["tags"].is_array() {
                            operation["tags"] = json!([table]);
                        }
                    }
                }
            }
            let name = studio.get("/control/v1/settings").await?["name"].clone();
            let title = options["title"].as_str().filter(|title| !title.is_empty()).map_or_else(
                || format!("{} API", name.as_str().filter(|n| !n.is_empty()).unwrap_or("Pawabase")),
                str::to_owned,
            );
            json!({
                "title": title,
                "intro": options["intro"],
                "sections": options["sections"],
                "environment": "local",
                "full_environment": "local",
                "project": name,
                "api_url": studio.url(),
                "version": "v1",
                "notes": options["notes"],
                "default_language": options["default_language"],
                "try_it": options["try_it"],
                "support": options["support"],
                "assistant": false,
                "document": document
            })
        }
        _ => return Err(nothing()),
    })
}
