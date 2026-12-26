//! The page that tells the project's own users how it is doing.

use kernel::Result;
use serde_json::{Value, json};

use crate::answer::nothing;
use crate::client::Studio;

/// The parts it can speak of: a name, the part of the server, and what that is for them.
const PARTS: [(&str, &str, &str); 5] = [
    ("Data API", "data", "Tables and the REST API"),
    ("Sign-in", "auth", "Accounts and sessions"),
    ("Files", "storage", "Uploads and downloads"),
    ("Realtime", "realtime", "Live updates"),
    ("Functions", "functions", "Your own code"),
];

/// `/studio/api/platform/status-page`: reads what somebody chose to show, or changes it. Before that, it is off and has every part.
pub async fn status_page(studio: &Studio, method: &str, body: Value) -> Result<Value> {
    if matches!(method, "PUT" | "PATCH") {
        studio
            .keep("page", "status", body.get("settings").unwrap_or(&body))
            .await?;
        studio
            .audit("status_page.updated", "status page", json!({}))
            .await?;
    } else if method != "GET" {
        return Err(nothing());
    }
    let kept = studio.kept_one("page", "status").await?;
    let settings = match kept {
        Some(mut page) => {
            if let Some(fields) = page.as_object_mut() {
                for own in ["id", "name", "created_at", "updated_at"] {
                    fields.remove(own);
                }
            }
            page
        }
        None => json!({
            "enabled": false,
            "title": "Status",
            "description": "",
            "contact_url": "",
            "components": PARTS.iter().map(|(name, source, about)| json!({"name": name, "source": source, "description": about})).collect::<Vec<_>>()
        }),
    };
    Ok(json!({"settings": settings, "preview": null, "sources": PARTS.map(|part| part.1)}))
}
