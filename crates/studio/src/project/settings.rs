//! The project's settings, except for how people sign in.
//!
//! The page has one list of names and values. A few of the names are known to the server and live where the part that uses them looks; every other one is a
//! plain value of the project, kept as it was sent.

use kernel::app::Changed;
use kernel::keys::Gate;
use kernel::{Error, Result};
use serde_json::{Map, Value, json};

use crate::client::Studio;
use crate::project::sign_in::auth;
use crate::project::words;

/// Everything the page of settings shows.
pub async fn settings(studio: &Studio) -> Result<Value> {
    let project = studio.get("/control/v1/settings").await?;
    let mut settings = match studio.app.setting("values").await? {
        Some(Value::Object(kept)) => kept,
        _ => Map::new(),
    };
    if let Some(realtime) = studio.app.setting("realtime").await? {
        settings.insert("realtime".into(), realtime);
    }
    if project["allowed_origins"]
        .as_array()
        .is_some_and(|o| !o.is_empty())
    {
        settings.insert("cors_origins".into(), project["allowed_origins"].clone());
    }
    if let Some(gate) = studio.app.setting("gate").await? {
        if gate["ip_allowlist"]
            .as_array()
            .is_some_and(|a| !a.is_empty())
        {
            settings.insert("ip_allowlist".into(), gate["ip_allowlist"].clone());
        }
        if gate["maintenance"].is_object() {
            settings.insert("maintenance".into(), gate["maintenance"].clone());
        }
    }
    Ok(json!({
        "id": "local",
        "project_name": project["name"],
        "settings": settings,
        "auth": auth(studio).await?,
        "created_at": studio
            .row("SELECT to_jsonb(min(created_at)) FROM pb.signing_keys", &[])
            .await
            .unwrap_or_default()
    }))
}

/// Changes the settings that were sent; `null` takes one away. All of them are looked at before anything is written, so one bad value changes nothing.
pub async fn change_settings(studio: &Studio, change: &Value) -> Result<()> {
    let Some(change) = change.as_object() else {
        return Ok(());
    };
    let mut values = match studio.app.setting("values").await? {
        Some(Value::Object(kept)) => kept,
        _ => Map::new(),
    };
    let mut gate: Gate = studio
        .app
        .setting("gate")
        .await?
        .and_then(|v| serde_json::from_value(v).ok())
        .unwrap_or_default();
    // everything is looked at before anything is written
    for (name, value) in change {
        match name.as_str() {
            "ip_allowlist" => {
                gate.ip_allowlist = words(value);
                if let Some(bad) = gate.ip_allowlist.iter().find(|ip| {
                    let (base, size) = ip
                        .split_once('/')
                        .map_or((ip.as_str(), None), |(base, bits)| (base, Some(bits)));
                    base.parse::<std::net::IpAddr>().is_err()
                        || size
                            .is_some_and(|bits| bits.parse::<u8>().map_or(true, |bits| bits > 128))
                }) {
                    return Err(Error::invalid(format!(
                        "\"{bad}\" is not an address or a range, such as 203.0.113.0/24."
                    )));
                }
            }
            "maintenance" => {
                gate.maintenance = if value.is_null() {
                    Default::default()
                } else {
                    serde_json::from_value(value.clone()).map_err(|e| {
                        Error::invalid(format!("Those maintenance settings cannot be used: {e}."))
                    })?
                }
            }
            "realtime" => {
                if !value.is_null() {
                    ::realtime::check_defaults(&studio.app, value)?;
                }
            }
            "cors_origins" => {}
            _ => {
                if name.is_empty() || name.len() > 100 {
                    return Err(Error::invalid("A value needs a name of up to 100 letters."));
                }
                if value.is_null() {
                    values.remove(name);
                } else {
                    values.insert(name.clone(), value.clone());
                }
            }
        }
    }
    if serde_json::to_string(&values).map_or(0, |v| v.len()) > 256 << 10 {
        return Err(Error::invalid("The plain values can have 256 KB together."));
    }
    if let Some(origins) = change.get("cors_origins") {
        studio
            .ask(
                "PATCH",
                "/control/v1/settings",
                Some(json!({"allowed_origins": words(origins)})),
            )
            .await?;
    }
    if let Some(r) = change.get("realtime") {
        let r = if r.is_null() { json!({}) } else { r.clone() };
        studio.app.set_setting("realtime", &r).await?;
        studio.app.tell("realtime").await?;
    }
    studio
        .app
        .set_setting(
            "gate",
            &serde_json::to_value(&gate).map_err(Error::internal)?,
        )
        .await?;
    studio
        .app
        .set_setting("values", &Value::Object(values))
        .await?;
    studio.app.changed(Changed::Keys).await?;
    studio
        .audit(
            "settings.updated",
            "settings",
            json!({"changed": change.keys().collect::<Vec<_>>()}),
        )
        .await
}
