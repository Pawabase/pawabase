//! How people sign in there, as settings here. Supabase tells them to whoever has an access token.

use serde_json::{Map, Value, json};

use super::{Move, Went};
use crate::engine::Result;
use crate::studio::{import::source::client, request::encode};

/// Providers known here by name; the others have to be set up by hand.
const KNOWN: [&str; 6] = ["google", "github", "microsoft", "apple", "discord", "facebook"];

/// What of their settings has a place here.
fn ours(theirs: &Value) -> Value {
    let mut said = Map::new();
    let mut put = |name: &str, value: Value| {
        said.insert(name.into(), value);
    };
    let on = |name: &str| theirs[name].as_bool();
    if let Some(closed) = on("disable_signup") {
        put("signup_enabled", json!(!closed));
    }
    if let Some(site) = theirs["site_url"].as_str().filter(|site| site.starts_with("http")) {
        put("site_url", json!(site.trim_end_matches('/')));
    }
    let also: Vec<&str> = theirs["uri_allow_list"]
        .as_str()
        .unwrap_or_default()
        .split(',')
        .map(str::trim)
        // `*` in the middle is not said here; at the end it is what an address means anyway
        .map(|url| url.trim_end_matches('*').trim_end_matches('/'))
        .filter(|url| url.contains("://") && !url.contains('*'))
        .collect();
    if !also.is_empty() {
        put("redirect_urls", json!(also));
    }
    if let Some(seconds) = theirs["jwt_exp"].as_i64() {
        put("access_token_seconds", json!(seconds.clamp(60, 3600)));
    }
    if let Some(least) = theirs["password_min_length"].as_i64() {
        put("password_policy", json!({"min_length": least.clamp(8, 72)}));
    }
    Value::Object(said)
}

impl Move {
    pub(super) async fn settings(&mut self) -> Result<Went> {
        self.results["settings"] = json!({"providers": []});
        let project = self.keys.project();
        if self.keys.access_token.is_empty() || project.contains('.') {
            return Ok(Went::Done);
        }
        let url = format!("https://api.supabase.com/v1/projects/{}/config/auth", encode(&project));
        let asked = client(false).get(url).bearer_auth(&self.keys.access_token).send().await;
        let theirs: Value = match asked {
            Ok(answer) if answer.status().is_success() => answer.json().await.unwrap_or_default(),
            _ => {
                self.warn("settings", "Supabase did not give the settings to this token".into());
                return Ok(Went::Done);
            }
        };
        // each by itself, so that one that does not fit leaves the others
        for (name, value) in ours(&theirs).as_object().into_iter().flatten() {
            let body = Some(json!({name: value}));
            if let Err(error) = self.studio.ask("PATCH", "/auth/v1/manage/settings", body).await {
                self.warn("settings", format!("{name}: {}", error.message));
            }
        }
        let mut moved = Vec::new();
        for (field, on) in theirs.as_object().into_iter().flatten() {
            let Some(name) =
                field.strip_prefix("external_").and_then(|rest| rest.strip_suffix("_enabled"))
            else {
                continue;
            };
            let id = theirs[format!("external_{name}_client_id")].as_str().unwrap_or_default();
            if *on != true || id.is_empty() {
                continue;
            }
            let here = if name == "azure" { "microsoft" } else { name };
            let secret = theirs[format!("external_{name}_secret")].as_str().unwrap_or_default();
            if !KNOWN.contains(&here) || secret.is_empty() || secret.contains("**") {
                self.warn("settings", format!("{here}: set it up again under Sign-in"));
                continue;
            }
            // Supabase takes several, for apps; the first is the website's
            let id = id.split(',').next().unwrap_or_default().trim();
            let body = json!({"client_id": id, "client_secret": secret, "enabled": true});
            let path = format!("/auth/v1/manage/providers/{here}");
            match self.studio.ask("PUT", &path, Some(body)).await {
                Ok(_) => moved.push(here.to_owned()),
                Err(error) => self.warn("settings", format!("{here}: {}", error.message)),
            }
        }
        if !moved.is_empty() {
            let text = "give each provider its new callback address: Sign-in shows it";
            self.warn("settings", text.into());
        }
        self.results["settings"]["providers"] = json!(moved);
        Ok(Went::Done)
    }
}

#[test]
fn takes_what_has_a_place_here() {
    let said = ours(&json!({
        "disable_signup": true, "site_url": "https://a.example/", "jwt_exp": 604800,
        "uri_allow_list": "https://a.example/**, https://*.b.example, app://in", "smtp_host": "x",
    }));
    assert_eq!(
        said,
        json!({
            "signup_enabled": false, "site_url": "https://a.example", "access_token_seconds": 3600,
            "redirect_urls": ["https://a.example", "app://in"],
        })
    );
}
