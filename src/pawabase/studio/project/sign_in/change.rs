//! Changing how people sign in.

use crate::engine::Result;
use serde_json::{Map, Value, json};

use crate::studio::client::Studio;
use crate::studio::project::secrets::value as secret;
use crate::studio::project::sign_in::emails::change_emails;
use crate::studio::project::sign_in::providers::change_providers;
use crate::studio::project::sign_in::unsupported::{refuse, unsupported};
use crate::studio::project::sign_in::{HELD, auth};

/// Where a setting is on the page, and where the sign-in part has the same one.
type Same = (&'static [&'static str], &'static [&'static str]);

/// The settings that are the same value in both, under other names.
const SAME: [Same; 41] = [
    (&["signup_enabled"], &["signup_enabled"]),
    (&["require_email_verification"], &["email_verification_required"]),
    (&["password_min_length"], &["password_policy", "min_length"]),
    (&["access_ttl"], &["access_token_seconds"]),
    (&["password_rules", "upper"], &["password_policy", "upper"]),
    (&["password_rules", "lower"], &["password_policy", "lower"]),
    (&["password_rules", "digit"], &["password_policy", "digit"]),
    (&["password_rules", "symbol"], &["password_policy", "symbol"]),
    (&["magic_link_enabled"], &["methods", "magic_link"]),
    (&["email_code_enabled"], &["methods", "email_code"]),
    (&["anonymous_enabled"], &["methods", "anonymous"]),
    (&["passkeys_enabled"], &["methods", "passkeys"]),
    (&["passkey_rp_id"], &["passkey_domain"]),
    (&["mfa_enabled"], &["mfa", "enabled"]),
    (&["site_url"], &["site_url"]),
    (&["redirect_urls"], &["redirect_urls"]),
    (&["default_roles"], &["default_roles"]),
    (&["lockout_threshold"], &["lockout", "attempts"]),
    (&["lockout_minutes"], &["lockout", "minutes"]),
    (&["allowed_email_domains"], &["allowed_email_domains"]),
    (&["blocked_email_domains"], &["blocked_email_domains"]),
    (&["directory", "passwords", "max_length"], &["password_policy", "max_length"]),
    (&["directory", "passwords", "min_unique"], &["password_policy", "min_unique"]),
    (&["directory", "passwords", "forbid_personal"], &["password_policy", "no_personal"]),
    (&["directory", "passwords", "history"], &["password_policy", "history"]),
    (&["directory", "passwords", "max_age_days"], &["password_policy", "max_age_days"]),
    (&["directory", "passwords", "breach_check"], &["password_policy", "check_leaks"]),
    (&["directory", "mfa", "grace_days"], &["mfa", "grace_days"]),
    (&["directory", "claims", "mode"], &["token_claims"]),
    (&["directory", "devices"], &["devices"]),
    (&["directory", "api_keys"], &["api_keys"]),
    (&["directory", "machines"], &["machines"]),
    (&["signup_form"], &["signup_form"]),
    (&["legal"], &["terms"]),
    (&["token_profiles"], &["token_profiles"]),
    (&["directory", "mfa", "email"], &["mfa", "email"]),
    (&["directory", "organizations", "create"], &["orgs", "create"]),
    (&["directory", "organizations", "max_per_user"], &["orgs", "max_per_user"]),
    (&["directory", "organizations", "custom_roles"], &["orgs", "custom_roles"]),
    (&["directory", "organizations", "max_custom_roles"], &["orgs", "max_custom_roles"]),
    (&["directory", "organizations", "domains"], &["orgs", "domains"]),
];

/// The whole block comes back each time; only what is in it and differs is changed.
pub async fn change_auth(studio: &Studio, after: &Value) -> Result<()> {
    let before = auth(studio).await?;
    refuse(&unsupported(), &before, after, "")?;
    // the new value of a setting, when it was sent and is another one than before
    let changed = |path: &[&str]| -> Option<Value> {
        let (mut now, mut was) = (after, &before);
        for part in path {
            now = now.get(*part)?;
            was = &was[*part];
        }
        (now != was).then(|| now.clone())
    };
    let mut change = Map::new();
    for (from, to) in SAME {
        if let Some(value) = changed(from) {
            put(&mut change, to, value);
        }
    }
    if let Some(captcha) = changed(&["captcha"]) {
        put(&mut change, &["captcha"], captcha_change(studio, &before["captcha"], captcha).await?);
    }
    // these say the same thing in another way
    if let Some(level) = changed(&["password_policy"]) {
        put(&mut change, &["password_policy", "no_common"], (level == "strict").into());
    }
    if let Some(seconds) = changed(&["refresh_ttl"]) {
        let days = ((seconds.as_i64().unwrap_or(0) + 86_399) / 86_400).max(1);
        put(&mut change, &["session_days"], days.into());
    }
    // there "none" is 0
    if let Some(most) = changed(&["max_sessions"]) {
        put(&mut change, &["max_sessions"], if most == 0 { 1000.into() } else { most });
    }
    if let Some(who) = changed(&["directory", "mfa", "require"]) {
        put(&mut change, &["mfa", "required"], (who == "all").into());
        put(&mut change, &["mfa", "required_admins"], (who == "admins").into());
    }
    if !change.is_empty() {
        studio.ask("PATCH", "/auth/v1/manage/settings", Some(Value::Object(change))).await?;
    }
    change_providers(studio, &before, after).await?;
    change_emails(studio, &before, after).await
}

/// Bot protection as it is sent on: without a secret that was not touched, with the value of one
/// of the project's secrets (`secret://NAME`), and with the actions that were taken out set back.
async fn captcha_change(studio: &Studio, before: &Value, mut after: Value) -> Result<Value> {
    match after["secret_key"].as_str() {
        Some(HELD) | None => {
            after.as_object_mut().map(|fields| fields.remove("secret_key"));
        }
        Some(given) => {
            if let Some(name) = given.strip_prefix("secret://") {
                after["secret_key"] = secret(studio, name).await?.into();
            }
        }
    }
    if let (Some(was), Some(now)) =
        (before["actions"].as_object(), after["actions"].as_object_mut())
    {
        for name in was.keys() {
            now.entry(name.clone()).or_insert(Value::Null);
        }
    }
    Ok(after)
}

/// Writes a value at a path of a change, and makes the objects on the way to it.
fn put(change: &mut Map<String, Value>, path: &[&str], value: Value) {
    let Some((last, way)) = path.split_last() else {
        return;
    };
    let mut at = change;
    for part in way {
        at = match at.entry(*part).or_insert_with(|| json!({})) {
            Value::Object(inside) => inside,
            _ => return,
        };
    }
    at.insert((*last).to_owned(), value);
}
