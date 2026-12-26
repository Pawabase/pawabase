//! What the page has and this server does not do.

use kernel::Result;
use serde_json::{Value, json};

use crate::answer::later;

/// What the pages start from (`AUTH_DEFAULTS` there), of what this server does not do. A choice equal to it asks for nothing.
pub fn unsupported() -> Value {
    json!({
        "token_profiles": [],
        "signup_form": {
            "sign_in_with": ["email"],
            "attributes": {},
            "custom": [],
            "steps": "auto"
        },
        "legal": {},
        "captcha": null,
        "directory": {
            "passwords": {
                "history": 0,
                "max_age_days": 0,
                "breach_check": false
            },
            "recovery": {
                "enabled": true,
                "link_minutes": 60,
                "revoke_sessions": true,
                "notify_change": true
            },
            "mfa": {
                "totp": true,
                "backup_codes": true,
                "backup_code_count": 10,
                "email_code_minutes": 10,
                "grace_days": 0
            },
            "devices": {
                "track": true,
                "notify_new": false,
                "remember_days": 0,
                "max_per_user": 0
            },
            "api_keys": {
                "enabled": false,
                "max_per_user": 10,
                "max_days": 365,
                "scoped": true
            },
            "avatars": {
                "enabled": true,
                "bucket": "avatars",
                "max_kb": 2048
            },
            "machines": {
                "enabled": false,
                "max_machines": 25,
                "max_keys_per_machine": 5,
                "max_days": 365,
                "token_minutes": 15
            },
            "claims": {"mode": "all"},
            "organizations": {"domains": true}
        }
    })
}

/// What the page calls a setting, for the words of a refusal.
fn called(path: &str) -> &str {
    match path {
        p if p.starts_with("token_profiles") => "Token profiles",
        p if p.starts_with("signup_form") => "Asking for more at sign-up",
        p if p.starts_with("legal") => "Terms people must accept",
        p if p.starts_with("captcha") => "Bot protection",
        "directory.passwords.history" => "Remembering old passwords",
        "directory.passwords.max_age_days" => "Passwords that expire",
        "directory.passwords.breach_check" => "Checking for leaked passwords",
        p if p.starts_with("directory.recovery") => "Changing how a new password is asked for",
        p if p.starts_with("directory.mfa") => "This choice for the second step",
        p if p.starts_with("directory.devices") => "Device rules",
        p if p.starts_with("directory.api_keys") => "API keys of people",
        p if p.starts_with("directory.avatars") => "Changing where profile pictures are kept",
        p if p.starts_with("directory.machines") => "Machine identities",
        p if p.starts_with("directory.claims") => "Choosing what tokens say",
        "directory.organizations.domains" => "Domains of organizations",
        _ => "This setting",
    }
}

/// Refuses what the server would not do, so that nothing on a page is only for show.
///
/// The page sends every setting back each time. One is let through when it is what the page starts from, or what it was before, or nothing at all.
pub fn refuse(usual: &Value, before: &Value, after: &Value, path: &str) -> Result<()> {
    match usual {
        Value::Object(fields) if !fields.is_empty() => {
            for (name, usual) in fields {
                if let Some(after) = after.get(name) {
                    refuse(
                        usual,
                        &before[name.as_str()],
                        after,
                        &if path.is_empty() {
                            name.clone()
                        } else {
                            format!("{path}.{name}")
                        },
                    )?;
                }
            }
            Ok(())
        }
        _ if after == usual
            || after == before
            || after.is_null()
            || matches!(after, Value::Object(o) if o.is_empty()) =>
        {
            Ok(())
        }
        _ => Err(later(called(path))),
    }
}
