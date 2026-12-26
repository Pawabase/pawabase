//! Reading how people sign in.

use kernel::Result;
use serde_json::{Map, Value, json};

use crate::client::Studio;
use crate::people::MAILS;
use crate::project::sign_in::HELD;
use crate::request::text;

/// A text with places for values as the page writes them, with one brace.
fn single(text: &str) -> String {
    text.replace("{{", "{").replace("}}", "}")
}
/// Every setting the page shows. A provider's secret is never among them.
pub async fn auth(studio: &Studio) -> Result<Value> {
    let settings = studio.get("/auth/v1/manage/settings").await?;
    let (policy, methods, mfa, orgs) = (
        &settings["password_policy"],
        &settings["methods"],
        &settings["mfa"],
        &settings["orgs"],
    );
    let providers: Map<String, Value> = studio.get("/auth/v1/manage/providers").await?["data"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|provider| provider["configured"] == true)
        .map(|provider| {
            let mut provider = provider.clone();
            let name = text(&provider, "name").to_owned();
            // the secret is never shown; what stands for it can be sent back
            if provider["has_secret"] == true {
                provider["client_secret"] = HELD.into();
            }
            if let Some(provider) = provider.as_object_mut() {
                for own in ["name", "has_secret", "configured"] {
                    provider.remove(own);
                }
            }
            (name, provider)
        })
        .collect();
    let emails: Map<String, Value> = studio
        .rows(
            "SELECT jsonb_build_object('name', name, 'subject', subject, \
             'text', text) FROM auth.templates",
            &[],
        )
        .await?
        .iter()
        .filter_map(|template| {
            let (kind, ..) = MAILS
                .iter()
                .find(|(_, ours, _)| *ours == text(template, "name"))?;
            Some((
                (*kind).to_owned(),
                json!({
                    "subject": single(text(template, "subject")),
                    "text": single(text(template, "text"))
                }),
            ))
        })
        .collect();
    Ok(json!({
        "signup_enabled": settings["signup_enabled"],
        "require_email_verification": settings["email_verification_required"]
            .as_bool()
            .unwrap_or(settings["email_ready"] == true),
        "password_policy": if policy["no_common"] == true { "strict" } else { "basic" },
        "password_min_length": policy["min_length"],
        "password_rules": {
            "upper": policy["upper"],
            "lower": policy["lower"],
            "digit": policy["digit"],
            "symbol": policy["symbol"]
        },
        "access_ttl": settings["access_token_seconds"],
        "refresh_ttl": settings["session_days"].as_i64().unwrap_or(30) * 86_400,
        "magic_link_enabled": methods["magic_link"],
        "email_code_enabled": methods["email_code"],
        "anonymous_enabled": methods["anonymous"],
        "passkeys_enabled": methods["passkeys"],
        "passkey_rp_id": settings["passkey_domain"],
        "mfa_enabled": mfa["enabled"],
        "site_url": settings["site_url"],
        "redirect_urls": settings["redirect_urls"],
        "providers": providers,
        "default_roles": settings["default_roles"],
        "emails": emails,
        "lockout_threshold": settings["lockout"]["attempts"],
        "lockout_minutes": settings["lockout"]["minutes"],
        "allowed_email_domains": settings["allowed_email_domains"],
        "blocked_email_domains": settings["blocked_email_domains"],
        "max_sessions": settings["max_sessions"],
        "directory": {
            "passwords": {
                "max_length": policy["max_length"],
                "min_unique": policy["min_unique"],
                "forbid_personal": policy["no_personal"],
                "history": 0,
                "max_age_days": 0,
                "breach_check": false
            },
            "mfa": {
                "totp": true,
                "email": mfa["email"],
                "backup_codes": true,
                "backup_code_count": 10,
                "email_code_minutes": 10,
                "require": if mfa["required"] == true {
                    "all"
                } else {
                    "off"
                },
                "grace_days": 0
            },
            "organizations": {
                "create": orgs["create"],
                "max_per_user": orgs["max_per_user"],
                "custom_roles": orgs["custom_roles"],
                "max_custom_roles": orgs["max_custom_roles"],
                "domains": true
            }
        }
    }))
}
