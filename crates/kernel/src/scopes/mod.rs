//! What an API key may be limited to.
//!
//! A key with no scopes may do what its kind allows; one with some may only make the requests
//! they name. `family:read` is looking (GET, HEAD, OPTIONS), `family:write` every other method,
//! `family:*` both, and `*` everything.
//!
//! Scopes only ever take away. What a key with a scope then sees is still up to the policies.

mod families;
mod presets;
#[cfg(test)]
mod tests;

use serde_json::{Value, json};

use crate::{Error, Result};
use families::{FAMILIES, Family};
use presets::PRESETS;

/// A scope's family (`None` for `*`, which is all of them) and its `read`, `write` or `*`.
/// Nothing when there is no such scope.
fn parts(scope: &str) -> Option<(Option<&'static Family>, &str)> {
    if scope == "*" {
        return Some((None, "*"));
    }
    let (id, kind) = scope.split_once(':')?;
    let family = FAMILIES.iter().find(|family| family.id == id)?;
    ["read", "write", "*"]
        .contains(&kind)
        .then_some((Some(family), kind))
}

/// The scopes without doubles, or why one cannot be given. `secret` is whether it is for a secret
/// key.
pub fn check(scopes: &[String], secret: bool) -> Result<Vec<String>> {
    let mut all: Vec<String> = Vec::new();
    for scope in scopes.iter().map(|scope| scope.trim()) {
        let (family, _) = parts(scope)
            .ok_or_else(|| Error::invalid(format!("There is no permission called \"{scope}\".")))?;
        if !secret && family.is_none_or(|family| family.manage) {
            return Err(Error::invalid(format!(
                "\"{scope}\" manages the project, so only a secret key can have it."
            )));
        }
        if !all.iter().any(|one| one == scope) {
            all.push(scope.into());
        }
    }
    Ok(all)
}

/// Whether `path` is `prefix` or below it: `/a/b` is below `/a`, and `/ab` is not.
pub fn below(path: &str, prefix: &str) -> bool {
    path.strip_prefix(prefix)
        .is_some_and(|rest| rest.is_empty() || rest.starts_with('/'))
}

/// Whether an address manages the project: `/control/…`, `/…/v1/manage/…`, and sending mail.
fn manages(path: &str) -> bool {
    let mut words = path.trim_start_matches('/').split('/');
    let first_three = (words.next(), words.next(), words.next());
    below(path, "/mail/v1/send")
        || matches!(
            first_three,
            (Some("control"), ..) | (_, Some("v1"), Some("manage"))
        )
}

/// Whether a key with these scopes may make this request.
pub fn allows(scopes: &[String], method: &str, path: &str) -> bool {
    if scopes.is_empty() {
        return true;
    }
    let manage = manages(path);
    // Calling a function, and what other services send, need no scope: they have rules of their
    // own. The status is for any key, so a program can find out whether its key works.
    let has_own_rules = below(path, "/functions/v1") || below(path, "/webhooks/v1");
    if !manage && has_own_rules || path == "/control/v1/status" {
        return true;
    }
    let looking = matches!(method, "GET" | "HEAD" | "OPTIONS");
    scopes
        .iter()
        .filter_map(|scope| parts(scope))
        .any(|(family, kind)| {
            let method_fits = match kind {
                "read" => looking,
                "write" => !looking,
                _ => true,
            };
            // `manage` has to be the same: `auth:*` is under /auth/v1, and so is managing users.
            let path_fits = family.is_none_or(|family| {
                family.manage == manage && family.under.iter().any(|prefix| below(path, prefix))
            });
            method_fits && path_fits
        })
}

/// All there is to choose from, for Studio.
pub fn catalog() -> Value {
    let families: Vec<Value> = FAMILIES
        .iter()
        .map(|family| {
            json!({
                "id": family.id,
                "group": family.group,
                "label": family.label,
                "description": family.about,
                "management": family.manage,
                "read": {"scope": format!("{}:read", family.id), "label": family.read},
                "write": {"scope": format!("{}:write", family.id), "label": family.write},
            })
        })
        .collect();
    let presets: Vec<Value> = PRESETS
        .iter()
        .map(|preset| {
            json!({
                "id": preset.id,
                "label": preset.label,
                "description": preset.about,
                "scopes": preset.scopes,
            })
        })
        .collect();
    json!({"families": families, "presets": presets})
}
