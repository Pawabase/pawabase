//! What an API key may be limited to. A key with no scopes may do what its kind allows; one with some may only make the requests they name.
//!
//! `family:read` is looking (GET, HEAD, OPTIONS), `family:write` every other method, `family:*` both, and `*` everything.

use serde_json::{Value, json};
use crate::{Error, Result};

struct Family { id: &'static str, group: &'static str, label: &'static str, about: &'static str, /// Only for secret keys: what runs the project, not what an app does.
    manage: bool, read: &'static str, write: &'static str, under: &'static [&'static str] }
const FAMILIES: &[Family] = &[
    Family { id: "data", group: "Your app", label: "Data", about: "Rows of your resources.", manage: false, read: "Read rows", write: "Create, change and delete rows", under: &["/rest/v1"] },
    Family { id: "storage", group: "Your app", label: "Files", about: "Objects in your buckets.", manage: false, read: "Download and list files", write: "Upload, replace and delete files", under: &["/storage/v1"] },
    Family { id: "auth", group: "Your app", label: "Sign-in", about: "Your app's own users signing up and in.", manage: false, read: "Read the signed-in user", write: "Sign up, sign in, change a profile", under: &["/auth/v1"] },
    Family { id: "realtime", group: "Your app", label: "Realtime", about: "Live channels.", manage: false, read: "Listen to channels", write: "Publish messages", under: &["/realtime/v1"] },
    Family { id: "users", group: "People", label: "Users", about: "The people who sign in to your app.", manage: true, read: "List and read users", write: "Create, edit, disable and delete users", under: &["/auth/v1/manage/users", "/auth/v1/manage/orgs", "/auth/v1/manage/history"] },
    Family { id: "roles", group: "People", label: "Roles and permissions", about: "What each role may do, including the roles every organization has and the permissions they can grant. Giving a role to a user needs the Users area.", manage: true, read: "List roles and permissions", write: "Create, change and delete roles", under: &["/auth/v1/manage/roles"] },
    Family { id: "resources", group: "Data", label: "Tables and policies", about: "The shape of your data and API: tables, schemas and policies.", manage: true, read: "Read tables and policies", write: "Create and change them, and migrate tables", under: &["/rest/v1/manage/tables", "/rest/v1/manage/policies", "/rest/v1/manage/types"] },
    Family { id: "database", group: "Data", label: "Database", about: "The SQL console and its tools.", manage: true, read: "Browse the database", write: "Run changes against it", under: &["/rest/v1/manage/sql"] },
    Family { id: "buckets", group: "Data", label: "Buckets", about: "Storage buckets and their rules.", manage: true, read: "List buckets", write: "Create, change and delete buckets", under: &["/storage/v1/manage"] },
    Family { id: "webhooks", group: "Automation", label: "Webhooks", about: "The webhooks sent when something happens, and those received from other services.", manage: true, read: "List webhooks and what was sent and received", write: "Create, change and delete webhooks, and send again", under: &["/webhooks/v1/manage"] },
    Family { id: "events", group: "Automation", label: "Events and jobs", about: "Events, schedules and the work waiting to run.", manage: true, read: "Read events, schedules and jobs", write: "Send events, schedule and retry jobs", under: &["/control/v1/events", "/functions/v1/manage/schedules", "/functions/v1/manage/runs"] },
    Family { id: "functions", group: "Automation", label: "Functions", about: "Your own code: writing and deploying it, its values, what starts it, and what it logged. Calling a function needs no scope.", manage: true, read: "Read functions and their runs", write: "Write, deploy, try and delete functions", under: &["/functions/v1/manage"] },
    Family { id: "mail", group: "Automation", label: "Mail", about: "Sending email, its templates and what was sent.", manage: true, read: "Read templates and what was sent", write: "Send mail and change templates", under: &["/mail/v1/manage", "/mail/v1/send"] },
    Family { id: "templates", group: "Automation", label: "Mail templates", about: "The emails sign-in sends.", manage: true, read: "Read templates", write: "Create, edit and delete templates", under: &["/auth/v1/manage/templates", "/auth/v1/manage/email"] },
    Family { id: "channels", group: "Automation", label: "Realtime channels", about: "Channel rules and connections.", manage: true, read: "Read channel rules", write: "Change channel rules", under: &["/realtime/v1/manage"] },
    Family { id: "keys", group: "Security", label: "API keys", about: "Making and revoking keys.", manage: true, read: "List keys", write: "Create, rotate and revoke keys", under: &["/control/v1/keys"] },
    Family { id: "secrets", group: "Security", label: "Secrets and settings", about: "The project's secrets and configuration.", manage: true, read: "Read settings", write: "Change secrets and settings", under: &["/functions/v1/manage/values", "/auth/v1/manage/settings", "/auth/v1/manage/providers", "/control/v1/settings"] },
    Family { id: "monitoring", group: "Monitoring", label: "Monitoring", about: "Logs, requests, metrics, alarms and usage.", manage: true, read: "Read logs, metrics and usage", write: "Manage alarms and dashboards", under: &["/control/v1/overview", "/control/v1/logs", "/control/v1/status", "/rest/v1/manage/openapi", "/functions/v1/manage/stats", "/realtime/v1/manage/stats", "/storage/v1/manage/stats"] },
    Family { id: "admin", group: "Administration", label: "Everything", about: "The whole management API, including installation-wide routes and the audit log.", manage: true, read: "Read anything", write: "Change anything", under: &["/auth/v1/manage", "/rest/v1/manage", "/storage/v1/manage", "/realtime/v1/manage", "/functions/v1/manage", "/webhooks/v1/manage", "/mail/v1", "/control/v1"] },
];
type Preset = (&'static str, &'static str, &'static str, &'static [&'static str]);
const PRESETS: &[Preset] = &[
    ("full", "Full access", "Everything the key's role allows. The default.", &[]),
    ("app-read", "Read-only app", "Read rows and files; change nothing.", &["data:read", "storage:read"]),
    ("app", "App backend", "Everything your app's own code does: data, files, sign-in, realtime.", &["data:*", "storage:*", "auth:*", "realtime:*"]),
    ("resources-only", "Resources only", "Rows and the shape of your data, nothing else.", &["data:*", "resources:*"]),
    ("users-read", "User directory (read)", "List and look up users.", &["users:read"]),
    ("users", "User manager", "Create, edit and disable users.", &["users:*"]),
    ("webhooks", "Webhook manager", "Manage webhooks and see their deliveries.", &["webhooks:*"]),
    ("monitoring", "Monitoring (read)", "Logs, metrics and usage, for a dashboard or an alerting tool.", &["monitoring:read"]),
    ("deploy", "Deploy and configure", "Change tables, policies, functions, templates, roles, buckets, webhooks and schedules: what a deploy pipeline does.", &["resources:*", "roles:*", "functions:*", "templates:*", "secrets:*", "buckets:*", "webhooks:*", "events:*"]),
    ("admin", "Administrator", "Manage the whole infrastructure.", &["admin:*"]),
];
fn parts(scope: &str) -> Option<(Option<&'static Family>, &str)> {
    if scope == "*" { return Some((None, "*")); }
    let (id, kind) = scope.split_once(':')?;
    Some((Some(FAMILIES.iter().find(|f| f.id == id)?), ["read", "write", "*"].contains(&kind).then_some(kind)?))
}
/// The scopes without doubles, or why one cannot be given.
pub fn check(scopes: &[String], secret: bool) -> Result<Vec<String>> {
    let mut all: Vec<String> = Vec::new();
    for scope in scopes.iter().map(|s| s.trim()) {
        let (family, _) = parts(scope).ok_or_else(|| Error::invalid(format!("There is no permission called \"{scope}\".")))?;
        if !secret && family.is_none_or(|f| f.manage) { return Err(Error::invalid(format!("\"{scope}\" manages the project, so only a secret key can have it."))); }
        if !all.iter().any(|a| a == scope) { all.push(scope.into()); }
    }
    Ok(all)
}
pub fn below(path: &str, prefix: &str) -> bool { path.strip_prefix(prefix).is_some_and(|rest| rest.is_empty() || rest.starts_with('/')) }
/// Whether a key with these scopes may make this request.
pub fn allows(scopes: &[String], method: &str, path: &str) -> bool {
    if scopes.is_empty() { return true; }
    let mut words = path.trim_start_matches('/').split('/');
    let manage = below(path, "/mail/v1/send") || matches!((words.next(), words.next(), words.next()), (Some("control"), ..) | (_, Some("v1"), Some("manage")));
    // calling a function, and what other services send, need no scope: they have rules of their own
    if !manage && (below(path, "/functions/v1") || below(path, "/webhooks/v1")) || path == "/control/v1/status" { return true; }
    let looking = matches!(method, "GET" | "HEAD" | "OPTIONS");
    scopes.iter().filter_map(|s| parts(s)).any(|(family, kind)| match kind { "read" => looking, "write" => !looking, _ => true } && family.is_none_or(|f| f.manage == manage && f.under.iter().any(|p| below(path, p))))
}
pub fn catalog() -> Value {
    json!({"families": FAMILIES.iter().map(|f| json!({"id": f.id, "group": f.group, "label": f.label, "description": f.about, "management": f.manage, "read": {"scope": format!("{}:read", f.id), "label": f.read}, "write": {"scope": format!("{}:write", f.id), "label": f.write}})).collect::<Vec<_>>(),
        "presets": PRESETS.iter().map(|(id, label, about, scopes)| json!({"id": id, "label": label, "description": about, "scopes": scopes})).collect::<Vec<_>>()})
}

#[cfg(test)]
mod tests {
    #[test]
    fn scopes() {
        for (scope, method, path, yes) in [("data:read", "GET", "/rest/v1/orders", true), ("data:read", "POST", "/rest/v1/orders", false), ("data:*", "GET", "/rest/v1/manage/tables", false), ("resources:read", "GET", "/rest/v1/manage/tables/orders", true),
            ("users:read", "GET", "/auth/v1/manage/usersx", false), ("auth:*", "GET", "/auth/v1/manage/users", false), ("admin:*", "DELETE", "/control/v1/keys/1", true), ("admin:*", "GET", "/rest/v1/orders", false), ("*", "DELETE", "/rest/v1/orders", true),
            ("data:read", "POST", "/functions/v1/hello", true), ("data:read", "GET", "/functions/v1/manage/values", false), ("monitoring:read", "GET", "/control/v1/logs", true), ("monitoring:read", "GET", "/control/v1/keys", false)] {
            assert_eq!(super::allows(&[scope.to_owned()], method, path), yes, "{scope} {method} {path}");
        }
        assert!(super::check(&["users:read".into()], false).is_err() && super::check(&["users:read".into()], true).is_ok() && super::check(&["nope:read".into()], true).is_err());
    }
}
