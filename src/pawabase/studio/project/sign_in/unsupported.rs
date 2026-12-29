//! What the page has and this server does not do.

use crate::engine::Result;
use serde_json::{Value, json};

use crate::studio::answer::later;

/// What the pages start from (`AUTH_DEFAULTS` there), of what this server does not do. A choice equal to it asks for nothing.
pub fn unsupported() -> Value {
    json!({
        "directory": {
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
                "email_code_minutes": 10
            },
            "avatars": {
                "enabled": true,
                "bucket": "avatars",
                "max_kb": 2048
            }
        }
    })
}

/// What the page calls a setting, for the words of a refusal.
fn called(path: &str) -> &str {
    match path {
        p if p.starts_with("directory.recovery") => "Changing how a new password is asked for",
        p if p.starts_with("directory.mfa") => "This choice for the second step",
        p if p.starts_with("directory.avatars") => "Changing where profile pictures are kept",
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
                        &if path.is_empty() { name.clone() } else { format!("{path}.{name}") },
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
