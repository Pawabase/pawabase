//! Users: people, roles, sessions, organizations and what happened when they signed in.
//!
//! The sign-in part owns all of it. A change that has rules goes through its API; the lists are read from its tables, since a page wants a person's roles,
//! organizations and last sign-in in one row. What this server does not do yet answers `not_here_yet`, and its lists are empty.

use crate::engine::Result;
use serde_json::{Value, json};

use crate::studio::answer::{Answer, done, later, nothing};
use crate::studio::client::Studio;
use crate::studio::project::secrets::value as secret;
use crate::studio::request::{Asked, encode, number};

mod activity;
mod insights;
mod mail;
mod orgs;
mod roles;
mod sessions;
mod user;
mod users;

pub use mail::MAILS;

/// `/studio/api/auth/…`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    Ok(match (method, parts) {
        // people
        ("GET", ["users"]) => users::people(studio, query).await?,
        ("POST", ["users"]) => users::create(studio, body).await?,
        (_, ["users", id, rest @ ..]) => {
            return user::one(studio, method, id, rest, query, body).await;
        }
        // the project's roles
        ("GET", ["roles"]) => roles::list(studio).await?,
        ("PUT", ["roles"]) => roles::save(studio, body).await?,
        ("DELETE", ["roles", name]) => return roles::remove(studio, name).await,
        // who is signed in, and how that went
        ("GET", ["sessions"]) => sessions::list(studio).await?,
        ("DELETE", ["sessions", id]) => {
            sessions::end(studio, None, id).await?;
            return done();
        }
        ("GET", ["events"]) => sessions::events(studio, query).await?,
        ("GET", ["insights"]) => {
            insights::insights(studio, number(query, "minutes", 60, 5, 400 * 1440)).await?
        }
        ("GET", ["stats"]) => insights::stats(studio).await?,
        // organizations
        ("GET", ["invitations"]) => {
            json!({"data": orgs::invitations::invitations(studio, None).await?})
        }
        ("DELETE", ["invitations", id]) => return orgs::invitations::revoke(studio, id).await,
        ("POST", ["invitations", id, "resend"]) => {
            return orgs::invitations::resend(studio, id).await;
        }
        ("GET", ["orgs"]) => orgs::list(studio).await?,
        ("POST", ["orgs"]) => orgs::create(studio, body).await?,
        (_, ["orgs", slug, rest @ ..]) => {
            return orgs::in_org(studio, method, slug, rest, query, body).await;
        }
        (_, ["org-roles", rest @ ..]) => {
            orgs::settings::org_roles(studio, method, rest, body).await?
        }
        (_, ["org-permissions", rest @ ..]) => {
            orgs::settings::org_permissions(studio, method, rest, body).await?
        }
        // the mail that signing in sends
        (_, ["mail", rest @ ..]) => return mail::mail(studio, method, rest, query, body).await,
        ("POST", ["token-profiles", "preview"]) => {
            studio.ask("POST", "/auth/v1/manage/token-profiles/preview", Some(body)).await?
        }
        // the sign-in part has these under the same names
        ("GET", ["privacy", "requests"]) => studio.get("/auth/v1/manage/data-requests").await?,
        ("GET", ["captcha"]) => {
            let hours = number(query, "hours", 24, 1, 168);
            studio.get(&format!("/auth/v1/manage/captcha?hours={hours}")).await?
        }
        ("GET", ["captcha", "keys"])
        | ("DELETE", ["captcha", "blocks", _])
        | (_, ["devices" | "api-keys" | "machines" | "sso-connections", ..]) => {
            let mut body = body;
            if let Some(name) = body["settings"]["client_secret"]
                .as_str()
                .and_then(|given| given.strip_prefix("secret://"))
            {
                body["settings"]["client_secret"] = secret(studio, name).await?.into();
            }
            let path: Vec<String> = parts.iter().map(|part| encode(part).to_string()).collect();
            let sent = (method != "GET" && method != "DELETE").then_some(body);
            let answer =
                studio.ask(method, &format!("/auth/v1/manage/{}", path.join("/")), sent).await?;
            if answer.is_null() {
                return done();
            }
            answer
        }
        // what this server does not do: its lists are empty, and changing it says so
        (_, ["backup" | "restore", ..]) => return Err(later("Moving people between projects")),
        _ => return Err(nothing()),
    }
    .into())
}
