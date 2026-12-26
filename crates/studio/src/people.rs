//! Users: people, roles, sessions, organizations and what happened when they signed in.

use std::time::Duration;
use chrono::{DateTime, Utc};
use kernel::{Error, Result, jobs::{Jobs, NewJob}};
use serde_json::{Value, json};
use crate::{Answer, Asked, S, asked, done, encode, later, nothing, number, text};

const PERSON: &str = "jsonb_build_object('id', u.id, 'email', u.email, 'is_anonymous', u.anonymous, 'username', u.username, 'name', u.name, 'phone', NULL, 'avatar_url', u.avatar_url,
  'email_verified', u.email_verified_at IS NOT NULL, 'email_verified_at', u.email_verified_at, 'user_metadata', u.user_metadata, 'app_metadata', u.app_metadata,
  'roles', ARRAY(SELECT r.role FROM auth.user_roles r WHERE r.user_id = u.id ORDER BY 1), 'permissions', u.permissions,
  'mfa_enabled', EXISTS (SELECT 1 FROM auth.mfa_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL),
  'mfa_factors', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', f.id, 'type', f.kind, 'created_at', f.created_at)), '[]') FROM auth.mfa_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL),
  'identities', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', i.id, 'provider', i.provider, 'email', i.email, 'last_sign_in_at', i.last_sign_in_at) ORDER BY i.id), '[]') FROM auth.identities i WHERE i.user_id = u.id),
  'organizations', (SELECT coalesce(jsonb_agg(jsonb_build_object('name', o.name, 'slug', o.slug, 'role', m.role) ORDER BY o.name), '[]') FROM auth.org_members m JOIN auth.orgs o ON o.id = m.org_id WHERE m.user_id = u.id),
  'created_at', u.created_at, 'last_sign_in_at', u.last_sign_in_at, 'disabled', u.blocked_at IS NOT NULL, 'disabled_at', u.blocked_at, 'locked_until', NULL, 'has_password', u.password IS NOT NULL,
  'last_sign_in_ip', (SELECT h.ip FROM auth.history h WHERE h.user_id = u.id AND h.kind = 'sign_in' AND h.success ORDER BY h.id DESC LIMIT 1))";
const OPEN: &str = "s.ended_at IS NULL AND s.expires_at > now()";
const ORG: &str = "jsonb_build_object('id', o.id, 'slug', o.slug, 'name', o.name, 'members', (SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id), 'max_members', o.max_members, 'suspended', o.suspended_at IS NOT NULL,
  'require_mfa', o.require_mfa, 'metadata', o.metadata, 'app_metadata', o.app_metadata, 'created_at', o.created_at)";
const INVITED: &str = "i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()";

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    Ok(match (method, p) {
        ("GET", ["users"]) => people(s, q).await?,
        ("POST", ["users"]) => {
            let made = s.ask("POST", "/auth/v1/manage/users", Some(json!({"email": body["email"], "password": body["password"], "name": text(&body, "name"), "email_verified": body["email_verified"] != false}))).await?;
            person(s, text(&made, "id")).await?
        }
        (_, ["users", id, rest @ ..]) => return one(s, method, id, rest, q, body).await,
        ("GET", ["roles"]) => json!({
            "data": s.rows("SELECT jsonb_build_object('name', r.key, 'description', r.description, 'permissions', r.permissions, 'members', (SELECT count(*) FROM auth.user_roles u WHERE u.role = r.key)) FROM auth.roles r ORDER BY r.key LIMIT 1000", &[]).await?,
            "permissions": s.rows("SELECT to_jsonb(p) FROM (SELECT unnest(permissions) p FROM auth.roles UNION SELECT unnest(permissions) FROM auth.users) x ORDER BY p", &[]).await?,
        }),
        ("PUT", ["roles"]) => {
            let name = text(&body, "name").trim();
            let there = s.row("SELECT to_jsonb(key) FROM auth.roles WHERE key = $1", &[&name]).await?.is_some();
            if there { s.ask("PATCH", &format!("/auth/v1/manage/roles/{}", encode(name)), Some(json!({"permissions": body["permissions"]}))).await?; }
            else { s.ask("POST", "/auth/v1/manage/roles", Some(json!({"key": name, "permissions": body["permissions"]}))).await?; }
            s.db().await?.execute("UPDATE auth.roles SET description = $2 WHERE key = $1", &[&name, &text(&body, "description")]).await?;
            json!({"name": name, "description": body["description"], "permissions": body["permissions"]})
        }
        ("DELETE", ["roles", name]) => { s.ask("DELETE", &format!("/auth/v1/manage/roles/{}", encode(name)), None).await?; return done(); }
        ("GET", ["sessions"]) => json!({"data": s.rows(&format!("SELECT jsonb_build_object('id', s.id, 'user_id', u.id, 'email', u.email, 'user_agent', s.user_agent, 'ip', s.ip, 'method', s.method, 'aal', s.aal, 'org', o.slug, 'created_at', s.created_at, 'last_refreshed_at', s.refreshed_at)
            FROM auth.sessions s JOIN auth.users u ON u.id = s.user_id LEFT JOIN auth.orgs o ON o.id = s.org_id WHERE {OPEN} ORDER BY s.refreshed_at DESC LIMIT 500"), &[]).await?}),
        ("DELETE", ["sessions", id]) => { end(s, None, id).await?; return done(); }
        ("GET", ["invitations"]) => json!({"data": invitations(s, None).await?}),
        ("DELETE", ["invitations", id]) => {
            let id: i64 = id.parse().map_err(|_| nothing())?;
            let email = s.row(&format!("UPDATE auth.org_invitations i SET revoked_at = now() WHERE i.id = $1 AND {INVITED} RETURNING to_jsonb(i.email)"), &[&id]).await?.ok_or_else(|| Error::not_found("That invitation is not open any more."))?;
            s.audit("invitation.revoked", email.as_str().unwrap_or_default(), json!({})).await?;
            return done();
        }
        ("POST", ["invitations", id, "resend"]) => {
            let id: i64 = id.parse().map_err(|_| nothing())?;
            let email = s.row(&format!("UPDATE auth.org_invitations i SET expires_at = now() + interval '7 days' WHERE i.id = $1 AND {INVITED} RETURNING to_jsonb(i.email)"), &[&id]).await?.ok_or_else(|| Error::not_found("That invitation is not open any more."))?;
            invite_mail(s, id, email.as_str().unwrap_or_default(), None).await?;
            return done();
        }
        ("GET", ["events"]) => json!({"data": s.rows("SELECT jsonb_build_object('id', h.id, 'at', h.at, 'created_at', h.at, 'kind', h.kind, 'method', h.method, 'email', h.email, 'user_id', h.user_id, 'success', h.success, 'reason', h.reason, 'ip', h.ip, 'user_agent', h.user_agent)
            FROM auth.history h WHERE ($1 = '' OR h.success = ($1 <> 'true')) ORDER BY h.id DESC LIMIT 200", &[&asked(q, "failed").unwrap_or("")]).await?}),
        ("GET", ["insights"]) => insights(s, number(q, "minutes", 60, 5, 400 * 1440)).await?,
        ("GET", ["stats"]) => s.row("SELECT jsonb_build_object('users', (SELECT count(*) FROM auth.users), 'verified', (SELECT count(*) FROM auth.users WHERE email_verified_at IS NOT NULL),
            'mfa', (SELECT count(DISTINCT user_id) FROM auth.mfa_factors WHERE confirmed_at IS NOT NULL), 'disabled', (SELECT count(*) FROM auth.users WHERE blocked_at IS NOT NULL),
            'signups_24h', (SELECT count(*) FROM auth.users WHERE created_at > now() - interval '1 day'), 'organizations', (SELECT count(*) FROM auth.orgs),
            'sign_ins_24h', (SELECT count(*) FROM auth.history WHERE kind = 'sign_in' AND success AND at > now() - interval '1 day'), 'failures_24h', (SELECT count(*) FROM auth.history WHERE kind = 'sign_in' AND NOT success AND at > now() - interval '1 day'),
            'providers', (SELECT coalesce(jsonb_agg(jsonb_build_object('provider', provider, 'users', n) ORDER BY n DESC), '[]') FROM (SELECT provider, count(*) n FROM auth.identities GROUP BY 1) x))", &[]).await?.unwrap_or_default(),
        ("GET", ["orgs"]) => {
            let data = s.rows(&format!("SELECT {ORG} FROM auth.orgs o ORDER BY o.id DESC LIMIT 1000"), &[]).await?;
            json!({"total": s.row("SELECT to_jsonb(count(*)) FROM auth.orgs", &[]).await?, "data": data})
        }
        ("POST", ["orgs"]) => {
            let (slug, name, owner) = (text(&body, "slug").trim(), text(&body, "name").trim(), text(&body, "owner_email").trim().to_lowercase());
            if name.is_empty() || !(1..=63).contains(&slug.len()) || !slug.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-') { return Err(Error::invalid("An organization needs a name, and a short name of lowercase letters, digits and dashes.")); }
            let most = body["max_members"].as_i64().filter(|m| *m > 0).map(|m| m.min(1_000_000) as i32);
            let mut client = s.db().await?;
            let tx = client.transaction().await?;
            let id: i64 = tx.query_opt("INSERT INTO auth.orgs (slug, name, max_members) VALUES ($1, $2, $3) ON CONFLICT (slug) DO NOTHING RETURNING id", &[&slug, &name, &most]).await?.ok_or_else(|| Error::conflict("There is an organization with that short name already.").code("already_exists"))?.get(0);
            if !owner.is_empty() && tx.execute("INSERT INTO auth.org_members (org_id, user_id, role) SELECT $1, id, 'owner' FROM auth.users WHERE lower(email) = $2", &[&id, &owner]).await? == 0 { return Err(Error::invalid(format!("Nobody here has the address {owner}."))); }
            tx.execute("INSERT INTO auth.org_audit (org_id, action, actor, target) VALUES ($1, 'created', 'admin', $2)", &[&id, &slug]).await?;
            tx.commit().await?;
            s.audit("org.created", slug, json!({})).await?;
            org(s, slug).await?
        }
        (_, ["orgs", slug, rest @ ..]) => return in_org(s, method, slug, rest, q, body).await,
        (_, ["org-roles", rest @ ..]) => org_roles(s, method, rest, body).await?,
        (_, ["org-permissions", rest @ ..]) => org_permissions(s, method, rest, body).await?,
        (_, ["mail", rest @ ..]) => return mail(s, method, rest, q, body).await,
        ("GET", ["devices" | "api-keys" | "machines" | "sso-connections"]) => json!({"data": []}),
        ("GET", ["privacy", "requests"]) => json!({"data": [], "requests": []}),
        (_, ["devices", ..]) => return Err(later("Remembered devices")),
        (_, ["api-keys", ..]) => return Err(later("API keys that belong to a person")),
        (_, ["machines", ..]) => return Err(later("Machine accounts")),
        (_, ["sso-connections", ..]) => return Err(later("Enterprise sign-in")),
        (_, ["captcha", ..]) => return Err(later("Bot protection")),
        (_, ["token-profiles", ..]) => return Err(later("Token profiles")),
        (_, ["backup" | "restore", ..]) => return Err(later("Moving people between projects")),
        _ => return Err(nothing()),
    }.into())
}

async fn lockout(s: &S) -> Result<(u32, i64)> {
    let set = s.get("/auth/v1/manage/settings").await?;
    Ok((set["lockout"]["attempts"].as_u64().unwrap_or(10) as u32, set["lockout"]["minutes"].as_i64().unwrap_or(15)))
}
/// Too many wrong passwords are counted in memory, not in the database.
fn locked(s: &S, person: &mut Value, attempts: u32) {
    let left = person["email"].as_str().and_then(|e| s.app.limits.over(&auth::counted("password", &e.to_lowercase()), attempts));
    if let Some(left) = left { person["locked_until"] = json!(Utc::now() + chrono::TimeDelta::from_std(left).unwrap_or_default()); }
}
async fn people(s: &S, q: &Asked) -> Result<Value> {
    let (limit, offset) = (number(q, "limit", 50, 1, 500), number(q, "offset", 0, 0, i64::MAX));
    let like = asked(q, "search").map(|t| format!("%{}%", t.trim().replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")));
    let field = match asked(q, "field") { Some("email") => "u.email ILIKE $1", Some("name") => "u.name ILIKE $1", Some("username") => "u.username ILIKE $1", Some("id") => "u.id ILIKE $1", _ => "(u.email ILIKE $1 OR u.name ILIKE $1 OR u.username ILIKE $1 OR u.id ILIKE $1)" };
    let (attempts, minutes) = lockout(s).await?;
    let mut only: Option<Vec<String>> = None;
    const FACTOR: &str = "EXISTS (SELECT 1 FROM auth.mfa_factors f WHERE f.user_id = u.id AND f.confirmed_at IS NOT NULL)";
    let status = match asked(q, "status") {
        Some("unverified") => "u.email_verified_at IS NULL".to_owned(), Some("disabled") => "u.blocked_at IS NOT NULL".into(), Some("mfa") => FACTOR.into(), Some("no_mfa") => format!("NOT {FACTOR}"),
        Some("locked") => {
            let tried = s.rows("SELECT DISTINCT to_jsonb(lower(email)) FROM auth.history WHERE kind = 'sign_in' AND NOT success AND email IS NOT NULL AND at > now() - make_interval(mins => $1::int)", &[&(minutes as i32 + 1)]).await?;
            only = Some(tried.iter().filter_map(Value::as_str).filter(|e| s.app.limits.over(&auth::counted("password", e), attempts).is_some()).map(str::to_owned).collect());
            "true".into()
        }
        _ => "true".into(),
    };
    let which = format!("($1::text IS NULL OR {field}) AND {status} AND ($2::text[] IS NULL OR lower(u.email) = ANY($2))");
    let total = s.row(&format!("SELECT to_jsonb(count(*)) FROM auth.users u WHERE {which}"), &[&like, &only]).await?;
    let mut data = s.rows(&format!("SELECT {PERSON} FROM auth.users u WHERE {which} ORDER BY u.created_at DESC, u.id LIMIT $3 OFFSET $4"), &[&like, &only, &limit, &offset]).await?;
    for one in &mut data { locked(s, one, attempts); }
    Ok(json!({"data": data, "total": total}))
}
async fn person(s: &S, id: &str) -> Result<Value> {
    let mut one = s.row(&format!("SELECT {PERSON} || jsonb_build_object('sessions', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', s.id, 'user_agent', s.user_agent, 'ip', s.ip, 'last_seen_at', s.refreshed_at, 'created_at', s.created_at) ORDER BY s.refreshed_at DESC), '[]')
        FROM auth.sessions s WHERE s.user_id = u.id AND {OPEN})) FROM auth.users u WHERE u.id = $1"), &[&id]).await?.ok_or_else(|| Error::not_found("There is no such person."))?;
    locked(s, &mut one, lockout(s).await?.0);
    Ok(one)
}
/// Ends one session; its token stops working now.
async fn end(s: &S, person: Option<&str>, id: &str) -> Result<()> {
    let row = s.db().await?.query_opt("UPDATE auth.sessions SET ended_at = now() WHERE id = $1 AND ($2::text IS NULL OR user_id = $2) AND ended_at IS NULL RETURNING greatest(0, extract(epoch FROM token_until - now()))::bigint, user_id", &[&id, &person]).await?.ok_or_else(|| Error::not_found("That session is over already."))?;
    s.app.end_sessions(&[id.to_owned()], row.get(0)).await?;
    s.audit("session.ended", row.get(1), json!({"session": id})).await
}
async fn one(s: &S, method: &str, id: &str, rest: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    let at = format!("/auth/v1/manage/users/{}", encode(id));
    Ok(match (method, rest) {
        ("GET", []) => person(s, id).await?,
        ("PATCH", []) => {
            let mut change = json!({});
            for same in ["email", "email_verified", "password", "name", "username", "roles", "user_metadata", "app_metadata", "avatar_url"] { if let Some(v) = body.get(same) { change[same] = v.clone(); } }
            if let Some(off) = body.get("disabled") { change["blocked"] = off.clone(); }
            if body["unlock"] == json!(true) {
                let now = person(s, id).await?;
                if let Some(email) = now["email"].as_str() { s.app.limits.forget(&auth::counted("password", &email.to_lowercase())); }
                s.audit("user.unlocked", id, json!({})).await?;
            }
            if change.as_object().is_some_and(|c| !c.is_empty()) { s.ask("PATCH", &at, Some(change)).await?; }
            person(s, id).await?
        }
        ("DELETE", []) => { s.ask("DELETE", &at, None).await?; return done(); }
        ("DELETE", ["avatar"]) => { s.ask("PATCH", &at, Some(json!({"avatar_url": ""}))).await?; return done(); }
        ("POST", ["mfa", "reset"]) => { s.ask("DELETE", &format!("{at}/mfa"), None).await?; return done(); }
        ("POST", ["sessions", "revoke"]) => s.ask("POST", &format!("{at}/sign-out"), Some(json!({}))).await?,
        ("DELETE", ["sessions", session]) => { end(s, Some(id), session).await?; return done(); }
        ("POST" | "DELETE", ["permissions"]) => {
            let these: Vec<String> = serde_json::from_value(body["permissions"].clone()).map_err(|_| Error::invalid("permissions is a list of words."))?;
            if these.len() > 200 || these.iter().any(|p| p.is_empty() || p.len() > 100 || !p.bytes().all(|b| b.is_ascii_graphic())) { return Err(Error::invalid("A permission is a word, like posts.write.")); }
            let sql = if method == "POST" { "UPDATE auth.users SET permissions = ARRAY(SELECT unnest(permissions) UNION SELECT unnest($2::text[]) ORDER BY 1) WHERE id = $1" } else { "UPDATE auth.users SET permissions = ARRAY(SELECT unnest(permissions) EXCEPT SELECT unnest($2::text[]) ORDER BY 1) WHERE id = $1" };
            if s.db().await?.execute(sql, &[&id, &these]).await? == 0 { return Err(Error::not_found("There is no such person.")); }
            s.audit("user.permissions_changed", id, json!({if method == "POST" { "given" } else { "taken" }: these})).await?;
            person(s, id).await?
        }
        ("GET", ["activity"]) => activity(s, id).await?,
        ("GET", ["timeline"]) => {
            let limit = number(q, "limit", 30, 1, 100);
            let before = asked(q, "before").map(|b| b.parse::<DateTime<Utc>>().map_err(|_| Error::invalid("before is a time."))).transpose()?;
            let data = s.rows(&format!("SELECT jsonb_build_object('id', id, 'type', type, 'at', at, 'ok', ok, 'title', title, 'detail', detail, 'ip', ip) FROM ({DID}) x WHERE ($2::text IS NULL OR type = $2) AND ($3::timestamptz IS NULL OR at < $3) ORDER BY at DESC LIMIT $4"), &[&id, &asked(q, "type"), &before, &limit]).await?;
            let next = if data.len() as i64 == limit { data.last().map(|l| l["at"].clone()) } else { None };
            json!({"data": data, "next_before": next})
        }
        ("POST", ["privacy", ..]) => return Err(later("Exporting and erasing one person's data")),
        ("DELETE", ["devices", _]) => return Err(later("Remembered devices")),
        _ => return Err(nothing()),
    }.into())
}
/// Everything one person did: signing in, changing their account, calling the project.
const DID: &str = "SELECT 'h' || id AS id, CASE WHEN kind IN ('sign_in', 'sign_out', 'mfa', 'mfa_asked', 'session_ended') THEN 'signin' ELSE 'account' END AS type, at, success AS ok, initcap(replace(kind, '_', ' ')) AS title, concat_ws(', ', nullif(method, ''), reason) AS detail, ip, NULL::text AS route FROM auth.history WHERE user_id = $1
  UNION ALL SELECT 'r' || id, 'request', at, status < 400, method || ' ' || path, status || ' in ' || ms || ' ms', ip, route FROM control.requests WHERE user_id = $1";
async fn activity(s: &S, id: &str) -> Result<Value> {
    let of = format!("WITH did AS ({DID}), year AS (SELECT * FROM did WHERE at > now() - interval '371 days')");
    let days = s.row(&format!("{of} SELECT coalesce(jsonb_object_agg(day, about), '{{}}') FROM (SELECT (at AT TIME ZONE 'UTC')::date AS day, jsonb_build_object('total', count(*), 'failed', count(*) FILTER (WHERE NOT ok), 'signin', count(*) FILTER (WHERE type = 'signin'), 'account', count(*) FILTER (WHERE type = 'account'), 'request', count(*) FILTER (WHERE type = 'request')) AS about FROM year GROUP BY 1) x"), &[&id]).await?;
    let sums = s.row(&format!("{of} SELECT jsonb_build_object('total', count(*), 'by_type', jsonb_build_object('signin', count(*) FILTER (WHERE type = 'signin'), 'account', count(*) FILTER (WHERE type = 'account'), 'request', count(*) FILTER (WHERE type = 'request')),
        'summary', jsonb_build_object('last_seen', max(at), 'active_days', count(DISTINCT (at AT TIME ZONE 'UTC')::date), 'failed', count(*) FILTER (WHERE NOT ok), 'error_rate', coalesce(round(100.0 * count(*) FILTER (WHERE NOT ok) / nullif(count(*), 0), 1), 0),
          'busiest_hour', mode() WITHIN GROUP (ORDER BY extract(hour FROM at AT TIME ZONE 'UTC')::int), 'addresses', count(DISTINCT ip),
          'top_routes', (SELECT coalesce(jsonb_agg(jsonb_build_object('route', route, 'count', n) ORDER BY n DESC), '[]') FROM (SELECT route, count(*) n FROM year WHERE route IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 5) t))) FROM year"), &[&id]).await?;
    let mut all = sums.unwrap_or_default();
    all["days"] = days.unwrap_or_default();
    all["weeks"] = json!(53);
    Ok(all)
}

async fn insights(s: &S, minutes: i64) -> Result<Value> {
    let step = [(15, 60), (60, 120), (360, 600), (1440, 1800), (10_080, 21_600), (20_160, 43_200)].into_iter().find(|(upto, _)| minutes <= *upto).map_or(86_400, |(_, step)| step);
    let now = Utc::now();
    let ago = |n: i64| now - Duration::from_secs((minutes * 60 * n) as u64);
    let sums = "SELECT jsonb_build_object('sign_ins', count(*) FILTER (WHERE success), 'failures', count(*) FILTER (WHERE NOT success), 'people', count(DISTINCT user_id) FILTER (WHERE success), 'new_users', (SELECT count(*) FROM auth.users WHERE created_at >= $1 AND created_at < $2)) FROM auth.history WHERE kind = 'sign_in' AND at >= $1 AND at < $2";
    let series = "SELECT jsonb_build_object('t', to_timestamp(p), 'sign_ins', coalesce(h.ok, 0), 'failures', coalesce(h.bad, 0), 'new_users', coalesce(n.n, 0)) FROM generate_series((extract(epoch FROM $1::timestamptz)::bigint / $2) * $2, extract(epoch FROM now())::bigint, $2) p
        LEFT JOIN (SELECT (extract(epoch FROM at)::bigint / $2) * $2 AS t, count(*) FILTER (WHERE success) ok, count(*) FILTER (WHERE NOT success) bad FROM auth.history WHERE kind = 'sign_in' AND at >= $1 GROUP BY 1) h ON h.t = p
        LEFT JOIN (SELECT (extract(epoch FROM created_at)::bigint / $2) * $2 AS t, count(*) n FROM auth.users WHERE created_at >= $1 GROUP BY 1) n ON n.t = p ORDER BY p";
    let since = ago(1);
    Ok(json!({
        "window_minutes": minutes, "step_seconds": step, "totals": s.row(sums, &[&since, &now]).await?, "previous": s.row(sums, &[&ago(2), &since]).await?, "series": s.rows(series, &[&since, &(step as i64)]).await?,
        "methods": s.rows("SELECT jsonb_build_object('method', method, 'sign_ins', count(*) FILTER (WHERE success), 'failures', count(*) FILTER (WHERE NOT success), 'people', count(DISTINCT user_id) FILTER (WHERE success)) FROM auth.history WHERE kind = 'sign_in' AND at >= $1 GROUP BY method ORDER BY count(*) FILTER (WHERE success) DESC, method", &[&since]).await?,
        "reasons": s.rows("SELECT jsonb_build_object('reason', coalesce(reason, kind), 'n', count(*)) FROM auth.history WHERE NOT success AND at >= $1 GROUP BY coalesce(reason, kind) ORDER BY count(*) DESC LIMIT 8", &[&since]).await?,
        "addresses": s.rows("SELECT jsonb_build_object('ip', ip, 'failures', count(*) FILTER (WHERE NOT success), 'sign_ins', count(*) FILTER (WHERE success), 'accounts', count(DISTINCT email) FILTER (WHERE NOT success), 'last', max(at)) FROM auth.history WHERE kind = 'sign_in' AND ip IS NOT NULL AND at >= $1 GROUP BY ip HAVING count(*) FILTER (WHERE NOT success) > 0 ORDER BY count(*) FILTER (WHERE NOT success) DESC LIMIT 8", &[&since]).await?,
        "hours": s.rows("SELECT jsonb_build_object('t', date_trunc('hour', at), 'n', count(*)) FROM auth.history WHERE kind = 'sign_in' AND success AND at >= $1 GROUP BY date_trunc('hour', at) ORDER BY date_trunc('hour', at)", &[&since]).await?,
    }))
}

async fn org_settings(s: &S) -> Result<auth::Orgs> { serde_json::from_value(s.get("/auth/v1/manage/settings").await?["orgs"].take()).map_err(Error::internal) }
async fn org_id(s: &S, slug: &str) -> Result<i64> { s.db().await?.query_opt("SELECT id FROM auth.orgs WHERE slug = $1", &[&slug]).await?.map(|r| r.get(0)).ok_or_else(|| Error::not_found("There is no such organization.")) }
async fn invitations(s: &S, org: Option<i64>) -> Result<Vec<Value>> {
    s.rows(&format!("SELECT jsonb_build_object('id', i.id, 'email', i.email, 'org', o.slug, 'org_name', o.name, 'role', i.role, 'created_at', i.created_at, 'expires_at', i.expires_at) FROM auth.org_invitations i JOIN auth.orgs o ON o.id = i.org_id WHERE {INVITED} AND ($1::bigint IS NULL OR o.id = $1) ORDER BY i.id DESC LIMIT 500"), &[&org]).await
}
async fn invite_mail(s: &S, id: i64, email: &str, redirect: Option<&str>) -> Result<()> {
    let payload = json!({"what": "invitation", "invitation": id, "redirect_to": redirect});
    Jobs::enqueue(&s.db().await?, &NewJob { started_by: "auth".into(), ..NewJob::new("auth_mail", email, payload) }).await?;
    s.app.jobs.wake();
    Ok(())
}
async fn org(s: &S, slug: &str) -> Result<Value> {
    let mut o = s.row(&format!("SELECT {ORG} FROM auth.orgs o WHERE o.slug = $1"), &[&slug]).await?.ok_or_else(|| Error::not_found("There is no such organization."))?;
    let id = o["id"].as_i64().unwrap_or_default();
    let members = s.rows("SELECT jsonb_build_object('user_id', u.id, 'email', u.email, 'name', u.name, 'role', m.role, 'joined_at', m.joined_at) FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 ORDER BY m.joined_at LIMIT 1000", &[&id]).await?;
    let open = invitations(s, Some(id)).await?;
    o["seats_used"] = json!(o["members"].as_i64().unwrap_or(0) + open.len() as i64);
    o["members"] = json!(members);
    o["invitations"] = json!(open);
    o["domains"] = json!([]);
    o["roles"] = auth::roles_of(&s.db().await?, &org_settings(s).await?, id).await?.iter().map(auth::Role::view).collect();
    o["teams"] = json!(s.rows("SELECT jsonb_build_object('slug', t.slug, 'name', t.name, 'description', t.description, 'role', t.role, 'members', ARRAY(SELECT user_id FROM auth.org_team_members m WHERE m.org_id = t.org_id AND m.team = t.slug)) FROM auth.org_teams t WHERE t.org_id = $1 ORDER BY t.name", &[&id]).await?);
    Ok(o)
}
async fn in_org(s: &S, method: &str, slug: &str, rest: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    let id = org_id(s, slug).await?;
    let role_there = async |key: &str| -> Result<()> { if auth::roles_of(&s.db().await?, &org_settings(s).await?, id).await?.iter().any(|r| r.key == key) { Ok(()) } else { Err(Error::invalid(format!("There is no role called \"{key}\" in this organization."))) } };
    let role = |body: &Value| body["role"].as_str().filter(|r| !r.is_empty()).unwrap_or("member").to_owned();
    // whatever leaves an organization without an owner is put back
    const NOBODY_LEFT: &str = "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1) AND NOT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = 'owner')";
    let refused = || Error::conflict("An organization needs an owner: make someone else one first.").code("last_owner");
    let (action, target, data): (&str, String, Value) = match (method, rest) {
        ("GET", []) => return Ok(org(s, slug).await?.into()),
        ("GET", ["audit"]) => {
            let before = asked(q, "before").and_then(|b| b.parse::<i64>().ok());
            let data = s.rows("SELECT jsonb_build_object('id', id, 'created_at', created_at, 'actor', actor, 'actor_email', actor_email, 'action', action, 'target', target, 'data', data) FROM auth.org_audit WHERE org_id = $1 AND ($2::bigint IS NULL OR id < $2) ORDER BY id DESC LIMIT 50", &[&id, &before]).await?;
            let next = if data.len() == 50 { data.last().map(|l| l["id"].clone()) } else { None };
            return Ok(json!({"data": data, "next": next}).into());
        }
        ("PATCH", []) => { let mut change = body.clone(); if let Some(c) = change.as_object_mut() { c.retain(|k, _| ["name", "metadata", "app_metadata", "max_members", "suspended", "require_mfa"].contains(&k.as_str())); }
            s.ask("PATCH", &format!("/auth/v1/manage/orgs/{id}"), Some(change)).await?; ("org.updated", slug.into(), json!({"fields": body.as_object().map(|b| b.keys().cloned().collect::<Vec<_>>())})) }
        ("DELETE", []) => { s.ask("DELETE", &format!("/auth/v1/manage/orgs/{id}"), None).await?; return done(); }
        ("POST", ["members"]) => {
            let (email, role) = (text(&body, "email").trim().to_lowercase(), role(&body));
            role_there(&role).await?;
            let user: String = s.db().await?.query_opt("SELECT id FROM auth.users WHERE lower(email) = $1", &[&email]).await?.map(|r| r.get(0)).ok_or_else(|| Error::invalid(format!("Nobody here has the address {email}. Invite them instead.")))?;
            let full: bool = s.db().await?.query_one("SELECT o.max_members IS NOT NULL AND o.max_members <= (SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id) FROM auth.orgs o WHERE o.id = $1", &[&id]).await?.get(0);
            if full { return Err(Error::conflict("Every seat in this organization is taken.").code("seat_limit")); }
            if s.db().await?.execute("INSERT INTO auth.org_members (org_id, user_id, role) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", &[&id, &user, &role]).await? == 0 { return Err(Error::conflict("They are a member already.").code("already_exists")); }
            ("member.added", email, json!({"role": role}))
        }
        ("PATCH", ["members", user]) => {
            let role = role(&body);
            role_there(&role).await?;
            let mut client = s.db().await?;
            let tx = client.transaction().await?;
            tx.execute("SELECT 1 FROM auth.orgs WHERE id = $1 FOR UPDATE", &[&id]).await?;
            if tx.execute("UPDATE auth.org_members SET role = $3 WHERE org_id = $1 AND user_id = $2", &[&id, user, &role]).await? == 0 { return Err(Error::not_found("They are not a member.")); }
            if tx.query_one(NOBODY_LEFT, &[&id]).await?.get(0) { return Err(refused()); }
            tx.commit().await?;
            ("member.role_changed", (*user).into(), json!({"role": role}))
        }
        ("DELETE", ["members", user]) => {
            let mut client = s.db().await?;
            let tx = client.transaction().await?;
            tx.execute("SELECT 1 FROM auth.orgs WHERE id = $1 FOR UPDATE", &[&id]).await?;
            if tx.execute("DELETE FROM auth.org_members WHERE org_id = $1 AND user_id = $2", &[&id, user]).await? == 0 { return Err(Error::not_found("They are not a member.")); }
            if tx.query_one(NOBODY_LEFT, &[&id]).await?.get(0) { return Err(refused()); }
            tx.commit().await?;
            ("member.removed", (*user).into(), json!({}))
        }
        ("POST", ["invitations"]) => {
            let (email, role) = (text(&body, "email").trim().to_lowercase(), role(&body));
            if !email.contains('@') { return Err(Error::invalid("A valid email address is needed.")); }
            role_there(&role).await?;
            let client = s.db().await?;
            if client.query_opt("SELECT 1 FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 AND lower(u.email) = $2", &[&id, &email]).await?.is_some() { return Err(Error::conflict("They are a member already.").code("already_exists")); }
            client.execute("UPDATE auth.org_invitations SET revoked_at = now() WHERE org_id = $1 AND lower(email) = $2 AND accepted_at IS NULL AND revoked_at IS NULL", &[&id, &email]).await?;
            let made: i64 = client.query_one("INSERT INTO auth.org_invitations (org_id, email, role, invited_by, expires_at) VALUES ($1, $2, $3, 'admin', now() + interval '7 days') RETURNING id", &[&id, &email, &role]).await?.get(0);
            drop(client);
            invite_mail(s, made, &email, body["redirect_to"].as_str().filter(|r| !r.is_empty())).await?;
            ("member.invited", email, json!({"role": role}))
        }
        ("PUT", ["roles", key]) => {
            let orgs = org_settings(s).await?;
            auth::role_key(key)?;
            if auth::project_roles(&orgs).iter().any(|r| r.key == *key) { return Err(Error::conflict("Every organization has that role; it cannot be changed here.")); }
            let wanted: Vec<String> = serde_json::from_value(body["permissions"].clone()).unwrap_or_default();
            let permissions = auth::check_permissions(&orgs, &wanted)?;
            s.db().await?.execute("INSERT INTO auth.org_roles (org_id, key, name, description, permissions) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, key) DO UPDATE SET name = excluded.name, description = excluded.description, permissions = excluded.permissions",
                &[&id, key, &body["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(key), &text(&body, "description"), &permissions]).await?;
            ("role.saved", (*key).into(), json!({"permissions": permissions}))
        }
        ("DELETE", ["roles", key]) => {
            let used: bool = s.db().await?.query_one("SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = $2) OR EXISTS (SELECT 1 FROM auth.org_teams WHERE org_id = $1 AND role = $2)", &[&id, key]).await?.get(0);
            if used { return Err(Error::conflict("Someone has this role: give them another one first.").code("in_use")); }
            s.db().await?.execute("DELETE FROM auth.org_roles WHERE org_id = $1 AND key = $2", &[&id, key]).await?;
            ("role.deleted", (*key).into(), json!({}))
        }
        ("PUT", ["teams", team]) => {
            auth::role_key(team)?;
            let role = body["role"].as_str().filter(|r| !r.is_empty());
            if role == Some("owner") { return Err(Error::invalid("A team cannot make its members owners.")); }
            if let Some(role) = role { role_there(role).await?; }
            s.db().await?.execute("INSERT INTO auth.org_teams (org_id, slug, name, description, role) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, slug) DO UPDATE SET name = excluded.name, description = excluded.description, role = excluded.role",
                &[&id, team, &body["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(team), &text(&body, "description"), &role]).await?;
            ("team.updated", (*team).into(), json!({"role": role}))
        }
        ("DELETE", ["teams", team]) => { s.db().await?.execute("DELETE FROM auth.org_teams WHERE org_id = $1 AND slug = $2", &[&id, team]).await?; ("team.deleted", (*team).into(), json!({})) }
        ("PUT", ["teams", team, "members", user]) => { s.db().await?.execute("INSERT INTO auth.org_team_members (org_id, team, user_id) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", &[&id, team, user]).await.map_err(|_| Error::invalid("Only a member can be in a team."))?; ("team.member_added", (*user).into(), json!({"team": team})) }
        ("DELETE", ["teams", team, "members", user]) => { s.db().await?.execute("DELETE FROM auth.org_team_members WHERE org_id = $1 AND team = $2 AND user_id = $3", &[&id, team, user]).await?; ("team.member_removed", (*user).into(), json!({"team": team})) }
        (_, ["domains", ..]) => return Err(later("Email domains of an organization")),
        _ => return Err(nothing()),
    };
    s.db().await?.execute("INSERT INTO auth.org_audit (org_id, action, actor, target, data) VALUES ($1, $2, 'admin', $3, $4)", &[&id, &action, &target, &data]).await?;
    s.audit(action, slug, json!({"target": target, "details": data})).await?;
    Ok(org(s, slug).await?.into())
}
async fn save_orgs(s: &S, change: Value) -> Result<()> { s.ask("PATCH", "/auth/v1/manage/settings", Some(json!({"orgs": change}))).await.map(|_| ()) }
async fn org_roles(s: &S, method: &str, rest: &[&str], body: Value) -> Result<Value> {
    let orgs = org_settings(s).await?;
    match (method, rest) {
        ("GET", []) => {}
        ("PUT" | "DELETE", [key]) => {
            let mut roles: Vec<Value> = orgs.roles.iter().map(|r| json!(r)).filter(|r| r["key"] != json!(key)).collect();
            if method == "PUT" { roles.push(json!({"key": key, "name": body["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(key), "description": text(&body, "description"), "permissions": body["permissions"]})); }
            save_orgs(s, json!({"roles": roles})).await?;
        }
        _ => return Err(nothing()),
    }
    let orgs = org_settings(s).await?;
    Ok(json!({"data": auth::project_roles(&orgs).iter().map(|r| { let mut v = r.view(); v["customized"] = json!(r.source == "built-in" && orgs.roles.iter().any(|o| o.key == r.key)); v }).collect::<Vec<_>>()}))
}
async fn org_permissions(s: &S, method: &str, rest: &[&str], body: Value) -> Result<Value> {
    let orgs = org_settings(s).await?;
    match (method, rest) {
        ("GET", []) => {}
        ("PUT" | "DELETE", [key]) => {
            let mut all: Vec<Value> = orgs.permissions.iter().map(|p| json!(p)).filter(|p| p["key"] != json!(key)).collect();
            if method == "PUT" { all.push(json!({"key": key, "description": text(&body, "description")})); }
            save_orgs(s, json!({"permissions": all})).await?;
        }
        _ => return Err(nothing()),
    }
    Ok(json!({"data": auth::catalog(&org_settings(s).await?).iter().map(|(key, about)| json!({"key": key, "description": about, "system": key.starts_with("org:")})).collect::<Vec<_>>()}))
}

/// What the pages call each mail, and what the server does.
pub const MAILS: [(&str, &str, &str); 9] = [("verify", "verify", "link"), ("magic_link", "magic", "link"), ("email_code", "email_code", "code"), ("recover", "recovery", "link"), ("mfa_code", "mfa_code", "code"), ("email_change", "email_change", "link"), ("invite", "invitation", "link"), ("exists", "account_exists", ""), ("test", "test", "")];
async fn mail(s: &S, method: &str, rest: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    Ok(match (method, rest) {
        ("GET", []) => { let on = s.app.settings.smtp_url.is_some(); json!({"own": null, "via": if on { "project" } else { "none" }, "from": s.app.settings.mail_from}) }
        ("PUT" | "DELETE", []) => return Err(Error::conflict("Mail is sent through the server's own mail account. Set SMTP_URL and MAIL_FROM where the server runs, and start it again.").code("set_on_server")),
        ("POST", ["test"]) => s.ask("POST", "/auth/v1/manage/email/test", Some(json!({"to": body["to"]}))).await?,
        ("GET", ["messages"]) => {
            let all = s.get("/auth/v1/manage/templates").await?;
            json!({"data": all["data"].as_array().map(|a| a.iter().filter_map(|t| {
                let (kind, _, needs) = MAILS.iter().find(|(_, ours, _)| *ours == text(t, "name"))?;
                let standard = if t["default"].is_object() { &t["default"] } else { t };
                let word = |name: &str| text(standard, name).replace("{{", "{").replace("}}", "}");
                Some(json!({"kind": kind, "subject": word("subject"), "text": word("text"), "needs": needs}))
            }).collect::<Vec<_>>())})
        }
        ("GET", ["log"]) => json!({"data": s.rows("SELECT jsonb_build_object('id', id, 'to', target, 'kind', CASE payload->>'what' WHEN 'magic' THEN 'magic_link' WHEN 'recovery' THEN 'recover' WHEN 'invitation' THEN 'invite' WHEN 'signup' THEN 'verify' ELSE payload->>'what' END, 'subject', coalesce(payload->>'subject', ''),
            'status', CASE WHEN state = 'waiting' THEN 'queued' WHEN state = 'running' THEN 'sending' WHEN state = 'done' AND coalesce((result->>'sent')::bool, false) THEN 'sent' ELSE 'failed' END, 'error', CASE WHEN state = 'done' AND NOT coalesce((result->>'sent')::bool, false) THEN 'Not sent: there was nobody to write to, or the server has no mail account.' ELSE error END,
            'sent_at', finished_at, 'created_at', created_at) FROM pb.jobs WHERE kind = 'auth_mail' ORDER BY id DESC LIMIT $1", &[&number(q, "limit", 100, 1, 500)]).await?}),
        _ => return Err(nothing()),
    }.into())
}
