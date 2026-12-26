//! `pawabase` and `admin`: the project's own API, from inside a function.

use std::sync::Arc;

use axum::body::{Body, to_bytes};
use axum::extract::Request;
use axum::http::request::Parts;
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use kernel::{App, Credential, Ctx, Error, Result};
use tower::ServiceExt;

use crate::bridge::turned_off;
use crate::state::Call;
use crate::wire;

/// The parts of the project's API a function may use. Managing the project (tables, keys, settings) is not a function's to do.
const SERVICES: [&str; 4] = ["/rest/v1/", "/auth/v1/", "/storage/v1/", "/realtime/v1/"];

/// The one part of managing an app's own code often does: its users.
const USERS: &str = "/auth/v1/manage/users";

/// The headers a function's request may bring along.
const PASSED: [&str; 12] = [
    "content-type",
    "accept",
    "prefer",
    "range",
    "idempotency-key",
    "x-request-id",
    "x-upsert",
    "if-match",
    "if-none-match",
    "cache-control",
    "content-disposition",
    "accept-language",
];

/// Whether a function may use an address of the project's API.
fn allowed(path: &str, admin: bool) -> bool {
    let plain = path.to_ascii_lowercase();
    let users = admin
        && (path == USERS
            || path
                .strip_prefix(USERS)
                .is_some_and(|rest| rest.starts_with('/')));
    let climbs = plain.contains("%2e")
        || plain.contains("%2f")
        || plain.split('/').any(|part| part == "." || part == "..");
    // managing always comes first: /<part>/v1/manage/…
    let part = plain.split('/').nth(3);
    SERVICES.iter().any(|service| path.starts_with(service))
        && !climbs
        && (users || !matches!(part, Some("manage" | "studio" | "")))
}

/// Passes a request on, as whoever called the function or, with `admin`, past every policy. It never leaves this program.
pub async fn forward(
    app: &Arc<App>,
    call: &Call,
    parts: &Parts,
    body: Body,
    to: &str,
    admin: bool,
) -> Result<Response> {
    if admin && !call.admin {
        return Err(turned_off("admin"));
    }
    let path = format!("/{to}");
    if !allowed(&path, admin) {
        return Err(Error::forbidden(format!("A function cannot use {path}.")).code("not_allowed"));
    }
    let router = app
        .router
        .get()
        .cloned()
        .ok_or_else(|| Error::unavailable("The project is still starting."))?;
    let uri = match parts.uri.query() {
        Some(query) => format!("{path}?{query}"),
        None => path.clone(),
    };
    let mut request = Request::builder()
        .method(&parts.method)
        .uri(uri)
        .body(body)
        .map_err(Error::internal)?;
    *request.headers_mut() = PASSED
        .iter()
        .filter_map(|name| Some((name.parse().ok()?, parts.headers.get(*name)?.clone())))
        .collect::<HeaderMap>();
    let credential = if admin {
        Credential::Secret {
            id: format!("function:{}", call.function),
        }
    } else {
        Credential::Function {
            name: call.function.clone(),
        }
    };
    request.extensions_mut().insert(Ctx {
        credential,
        caller: if admin { None } else { call.caller.clone() },
        ip: call.ip.clone(),
        agent: call.agent.clone(),
        method: parts.method.to_string(),
        path,
        depth: call.depth + 1,
        values: app.keys().values.clone(),
    });
    let (mut answer, body) = router
        .oneshot(request)
        .await
        .unwrap_or_else(|never| match never {})
        .into_parts();
    for name in [
        "connection",
        "transfer-encoding",
        "content-length",
        "date",
        "server",
    ] {
        answer.headers.remove(name);
    }
    let body = to_bytes(body, wire::LARGEST).await.map_err(|_| {
        Error::new(
            StatusCode::BAD_GATEWAY,
            "too_large",
            "The project's answer is too large for a function. Ask for less.",
        )
    })?;
    Ok(Response::from_parts(answer, Body::from(body)))
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_function_cannot_manage_the_project() {
        for (path, admin, yes) in [
            ("/rest/v1/tasks", false, true),
            ("/auth/v1/user", false, true),
            ("/storage/v1/a/manage.png", false, true),
            ("/auth/v1/manage/users", true, true),
            ("/auth/v1/manage/users/1", true, true),
            ("/auth/v1/manage/users", false, false),
            ("/auth/v1/manage/admins", true, false),
            ("/auth/v1/manage/usersx", true, false),
            ("/auth/v1/manage/users/../admins", true, false),
            ("/auth/v1/manage/users/%2e%2e/admins", true, false),
            ("/rest/v1/manage/sql", true, false),
            ("/rest/v1/Manage/sql", true, false),
            ("/control/v1/keys", true, false),
            ("/functions/v1/manage/values", true, false),
            ("/auth/v1/studio/refresh", true, false),
            ("/rest/v1", true, false),
        ] {
            assert_eq!(super::allowed(path, admin), yes, "{path} {admin}");
        }
    }
}
