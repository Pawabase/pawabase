//! The list of people, and reading one of them.

use chrono::Utc;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::people::sessions::OPEN;
use crate::request::{Asked, asked, number, text};

/// A person as the pages show them. Their password is only told of as there or not.
const PERSON: &str = "jsonb_build_object('id', u.id, 'email', u.email, \
             'is_anonymous', u.anonymous, 'username', u.username, 'name', u.name, 'phone', \
             NULL, 'avatar_url', u.avatar_url,
  'email_verified', u.email_verified_at IS NOT NULL, 'email_verified_at', \
             u.email_verified_at, 'user_metadata', u.user_metadata, 'app_metadata', \
             u.app_metadata,
  'roles', ARRAY(SELECT r.role FROM auth.user_roles r WHERE r.user_id = u.id ORDER BY \
             1), 'permissions', u.permissions,
  'mfa_enabled', EXISTS (SELECT 1 FROM auth.mfa_factors f WHERE f.user_id = u.id AND \
             f.confirmed_at IS NOT NULL),
  'mfa_factors', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', f.id, 'type', \
             f.kind, 'created_at', f.created_at)), '[]') FROM auth.mfa_factors f WHERE \
             f.user_id = u.id AND f.confirmed_at IS NOT NULL),
  'identities', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', i.id, 'provider', \
             i.provider, 'email', i.email, 'last_sign_in_at', i.last_sign_in_at) ORDER BY \
             i.id), '[]') FROM auth.identities i WHERE i.user_id = u.id),
  'organizations', (SELECT coalesce(jsonb_agg(jsonb_build_object('name', o.name, 'slug', \
             o.slug, 'role', m.role) ORDER BY o.name), '[]') FROM auth.org_members m JOIN \
             auth.orgs o ON o.id = m.org_id WHERE m.user_id = u.id),
  'created_at', u.created_at, 'last_sign_in_at', u.last_sign_in_at, 'disabled', \
             u.blocked_at IS NOT NULL, 'disabled_at', u.blocked_at, 'locked_until', NULL, \
             'has_password', u.password IS NOT NULL,
  'last_sign_in_ip', (SELECT h.ip FROM auth.history h WHERE h.user_id = u.id AND h.kind \
             = 'sign_in' AND h.success ORDER BY h.id DESC LIMIT 1))";

/// How many wrong passwords lock an account, and for how many minutes.
async fn lockout(studio: &Studio) -> Result<(u32, i64)> {
    let set = studio.get("/auth/v1/manage/settings").await?;
    Ok((
        set["lockout"]["attempts"].as_u64().unwrap_or(10) as u32,
        set["lockout"]["minutes"].as_i64().unwrap_or(15),
    ))
}

/// Too many wrong passwords are counted in memory, not in the database, so whether somebody is locked out is put in here.
fn locked(studio: &Studio, person: &mut Value, attempts: u32) {
    let left = person["email"].as_str().and_then(|e| {
        studio
            .app
            .limits
            .over(&auth::counted("password", &e.to_lowercase()), attempts)
    });
    if let Some(left) = left {
        person["locked_until"] =
            json!(Utc::now() + chrono::TimeDelta::from_std(left).unwrap_or_default());
    }
}

/// A page of people, searched and filtered as the page asked, and how many fit in all.
///
/// Who is locked out is not in the database. For that filter, the addresses that failed lately are looked up in the counts, and only those are read.
pub async fn people(studio: &Studio, query: &Asked) -> Result<Value> {
    let (limit, offset) = (
        number(query, "limit", 50, 1, 500),
        number(query, "offset", 0, 0, i64::MAX),
    );
    let like = asked(query, "search").map(|t| {
        format!(
            "%{}%",
            t.trim()
                .replace('\\', "\\\\")
                .replace('%', "\\%")
                .replace('_', "\\_")
        )
    });
    let field = match asked(query, "field") {
        Some("email") => "u.email ILIKE $1",
        Some("name") => "u.name ILIKE $1",
        Some("username") => "u.username ILIKE $1",
        Some("id") => "u.id ILIKE $1",
        _ => {
            "(u.email ILIKE $1 OR u.name ILIKE $1 OR u.username ILIKE $1 \
             OR u.id ILIKE $1)"
        }
    };
    let (attempts, minutes) = lockout(studio).await?;
    let mut only: Option<Vec<String>> = None;
    const FACTOR: &str = "EXISTS (SELECT 1 FROM auth.mfa_factors f WHERE f.user_id = \
             u.id AND f.confirmed_at IS NOT NULL)";
    let status = match asked(query, "status") {
        Some("unverified") => "u.email_verified_at IS NULL".to_owned(),
        Some("disabled") => "u.blocked_at IS NOT NULL".into(),
        Some("mfa") => FACTOR.into(),
        Some("no_mfa") => format!("NOT {FACTOR}"),
        Some("locked") => {
            let tried = studio
                .rows(
                    "SELECT DISTINCT to_jsonb(lower(email)) FROM auth.history \
             WHERE kind = 'sign_in' AND NOT success AND email IS NOT NULL AND at > now() - \
             make_interval(mins => $1::int)",
                    &[&(minutes as i32 + 1)],
                )
                .await?;
            only = Some(
                tried
                    .iter()
                    .filter_map(Value::as_str)
                    .filter(|e| {
                        studio
                            .app
                            .limits
                            .over(&auth::counted("password", e), attempts)
                            .is_some()
                    })
                    .map(str::to_owned)
                    .collect(),
            );
            "true".into()
        }
        _ => "true".into(),
    };
    let which = format!(
        "($1::text IS NULL OR {field}) AND {status} AND ($2::text[] \
             IS NULL OR lower(u.email) = ANY($2))"
    );
    let total = studio
        .row(
            &format!("SELECT to_jsonb(count(*)) FROM auth.users u WHERE {which}"),
            &[&like, &only],
        )
        .await?;
    let mut data = studio
        .rows(
            &format!(
                "SELECT {PERSON} FROM auth.users u WHERE {which} ORDER BY \
             u.created_at DESC, u.id LIMIT $3 OFFSET $4"
            ),
            &[&like, &only, &limit, &offset],
        )
        .await?;
    for one in &mut data {
        locked(studio, one, attempts);
    }
    Ok(json!({"data": data, "total": total}))
}

/// Makes a person. They count as verified unless the page says otherwise: an admin typed the address.
pub async fn create(studio: &Studio, body: Value) -> Result<Value> {
    let made = studio
        .ask(
            "POST",
            "/auth/v1/manage/users",
            Some(json!({
                "email": body["email"],
                "password": body["password"],
                "name": text(&body, "name"),
                "email_verified": body["email_verified"] != false
            })),
        )
        .await?;
    Ok(person(studio, text(&made, "id")).await?)
}

/// One person, with the sessions they have open.
pub async fn person(studio: &Studio, id: &str) -> Result<Value> {
    let mut one = studio
        .row(
            &format!(
                "SELECT {PERSON} || jsonb_build_object('sessions', (SELECT \
             coalesce(jsonb_agg(jsonb_build_object('id', s.id, 'user_agent', s.user_agent, \
             'ip', s.ip, 'last_seen_at', s.refreshed_at, 'created_at', s.created_at) ORDER BY \
             s.refreshed_at DESC), '[]')
        FROM auth.sessions s WHERE s.user_id = u.id AND {OPEN})) FROM auth.users u WHERE \
             u.id = $1"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such person."))?;
    locked(studio, &mut one, lockout(studio).await?.0);
    Ok(one)
}
