//! Organizations: companies or teams the project's people belong to.
//!
//! `members`, `roles` and `teams` each change one thing of one organization. Every such change ends the same way, in [`in_org`]: it is written in the
//! organization's own log and in the project's, and the answer is the whole organization as it is now.

use crate::engine::{Error, Result};
use ax1s_db::{Record, Sql, sql};
use serde_json::{Value, json};

use crate::studio::answer::{Answer, done, nothing};
use crate::studio::client::Studio;
use crate::studio::people::orgs::invitations::invitations;
use crate::studio::people::orgs::settings::org_settings;
use crate::studio::request::{Asked, asked, encode, text};

pub mod invitations;
mod members;
mod roles;
pub mod settings;
mod teams;

/// An organization in the list.
const ORG: &str = "jsonb_build_object('id', o.id, 'slug', o.slug, 'name', \
             o.name, 'members', (SELECT count(*) FROM auth.org_members m WHERE m.org_id = \
             o.id), 'max_members', o.max_members, 'suspended', o.suspended_at IS NOT NULL,
  'require_mfa', o.require_mfa, 'metadata', o.metadata, 'app_metadata', o.app_metadata, \
             'created_at', o.created_at)";
/// What a change came to, for the logs: what was done, to whom, and the rest of it.
pub type Done = (&'static str, String, Value);

/// The newest organizations, and how many there are.
pub async fn list(studio: &Studio) -> Result<Value> {
    let data = studio
        .rows(&format!("SELECT {ORG} FROM auth.orgs o ORDER BY o.id DESC LIMIT 1000"), &[])
        .await?;
    Ok(json!({
        "total": studio.row("SELECT to_jsonb(count(*)) FROM auth.orgs", &[]).await?,
        "data": data
    }))
}

/// Makes an organization, with its owner when the page names one. Both are made, or neither.
pub async fn create(studio: &Studio, body: Value) -> Result<Value> {
    let (slug, name, owner) = (
        text(&body, "slug").trim(),
        text(&body, "name").trim(),
        text(&body, "owner_email").trim().to_lowercase(),
    );
    if name.is_empty()
        || !(1..=63).contains(&slug.len())
        || !slug.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    {
        return Err(Error::invalid(
            "An organization needs a name, and a short name of lowercase \
             letters, digits and dashes.",
        ));
    }
    let most = body["max_members"].as_i64().filter(|m| *m > 0).map(|m| m.min(1_000_000) as i32);
    let db = studio.db();
    let tx = db.begin().await?;
    let id: i64 = tx
        .maybe::<Record>(sql!(
            "INSERT INTO auth.orgs (slug, name, max_members) VALUES ({slug}, \
             {name}, {most}) ON CONFLICT (slug) DO NOTHING RETURNING id"
        ))
        .await?
        .ok_or_else(|| {
            Error::conflict("There is an organization with that short name already.")
                .code("already_exists")
        })?
        .get(0);
    if !owner.is_empty()
        && tx
            .run(sql!(
                "INSERT INTO auth.org_members (org_id, user_id, role) SELECT \
             {id}, id, 'owner' FROM auth.users WHERE lower(email) = {owner}"
            ))
            .await?
            == 0
    {
        return Err(Error::invalid(format!("Nobody here has the address {owner}.")));
    }
    tx.run(sql!(
        "INSERT INTO auth.org_audit (org_id, action, actor, target) \
             VALUES ({id}, 'created', 'admin', {slug})"
    ))
    .await?;
    tx.commit().await?;
    studio.audit("org.created", slug, json!({})).await?;
    Ok(org(studio, slug).await?)
}

/// One organization, with its members, open invitations, roles and teams. An invitation that is open takes a seat.
async fn org(studio: &Studio, slug: &str) -> Result<Value> {
    let mut o = studio
        .row(&format!("SELECT {ORG} FROM auth.orgs o WHERE o.slug = $1"), &[&slug])
        .await?
        .ok_or_else(|| Error::not_found("There is no such organization."))?;
    let id = o["id"].as_i64().unwrap_or_default();
    let members = studio
        .rows(
            "SELECT jsonb_build_object('user_id', u.id, 'email', \
             u.email, 'name', u.name, 'role', m.role, 'joined_at', m.joined_at) FROM \
             auth.org_members m JOIN auth.users u ON u.id = m.user_id WHERE m.org_id = $1 \
             ORDER BY m.joined_at LIMIT 1000",
            &[&id],
        )
        .await?;
    let open = invitations(studio, Some(id)).await?;
    o["seats_used"] = json!(o["members"].as_i64().unwrap_or(0) + open.len() as i64);
    o["members"] = json!(members);
    o["invitations"] = json!(open);
    o["domains"] = studio.get(&format!("/auth/v1/manage/orgs/{id}/domains")).await?["data"].take();
    o["roles"] = crate::auth::roles_of(studio.db(), &org_settings(studio).await?, id)
        .await?
        .iter()
        .map(crate::auth::Role::view)
        .collect();
    o["teams"] = json!(
        studio
            .rows(
                "SELECT jsonb_build_object('slug', t.slug, 'name', t.name, \
         'description', t.description, 'role', t.role, 'members', ARRAY(SELECT user_id \
         FROM auth.org_team_members m WHERE m.org_id = t.org_id AND m.team = t.slug)) FROM \
         auth.org_teams t WHERE t.org_id = $1 ORDER BY t.name",
                &[&id]
            )
            .await?
    );
    Ok(o)
}

/// The id of an organization, by the short name its address has.
async fn org_id(studio: &Studio, slug: &str) -> Result<i64> {
    studio
        .db()
        .maybe_value(sql!("SELECT id FROM auth.orgs WHERE slug = {slug}"))
        .await?
        .ok_or_else(|| Error::not_found("There is no such organization."))
}

/// `/studio/api/auth/orgs/{slug}…`.
pub async fn in_org(
    studio: &Studio,
    method: &str,
    slug: &str,
    rest: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    let id = org_id(studio, slug).await?;
    let (action, target, data): Done = match (method, rest) {
        // these change nothing, or leave nothing to show
        ("GET", []) => return Ok(org(studio, slug).await?.into()),
        ("GET", ["audit"]) => return history(studio, id, query).await,
        ("DELETE", []) => {
            studio.ask("DELETE", &format!("/auth/v1/manage/orgs/{id}"), None).await?;
            return done();
        }
        ("PATCH", []) => change(studio, id, slug, body).await?,
        ("POST", ["members"]) => members::add(studio, id, body).await?,
        ("PATCH", ["members", user]) => members::change(studio, id, user, body).await?,
        ("DELETE", ["members", user]) => members::remove(studio, id, user).await?,
        ("POST", ["invitations"]) => invitations::invite(studio, id, body).await?,
        ("PUT", ["roles", key]) => roles::save(studio, id, key, body).await?,
        ("DELETE", ["roles", key]) => roles::remove(studio, id, key).await?,
        ("PUT", ["teams", team]) => teams::save(studio, id, team, body).await?,
        ("DELETE", ["teams", team]) => teams::remove(studio, id, team).await?,
        ("PUT", ["teams", team, "members", user]) => {
            teams::add_member(studio, id, team, user).await?
        }
        ("DELETE", ["teams", team, "members", user]) => {
            teams::remove_member(studio, id, team, user).await?
        }
        (_, ["domains", rest @ ..]) => domains(studio, method, id, rest, body).await?,
        _ => return Err(nothing()),
    };
    let sql = "INSERT INTO auth.org_audit (org_id, action, actor, target, \
             data) VALUES ($1, $2, 'admin', $3, $4)";
    studio.db().run(Sql::numbered(sql, &[&id, &action, &target, &data])).await?;
    studio.audit(action, slug, json!({"target": target, "details": data})).await?;
    Ok(org(studio, slug).await?.into())
}

/// Its email domains: added, changed, proved and removed through the sign-in part.
async fn domains(
    studio: &Studio,
    method: &str,
    id: i64,
    rest: &[&str],
    body: Value,
) -> Result<Done> {
    let all = format!("/auth/v1/manage/orgs/{id}/domains");
    let (action, path, domain, sent) = match (method, rest) {
        ("POST", []) => {
            let domain = body["domain"].as_str().unwrap_or_default().to_owned();
            ("domain.added", all, domain, Some(body.clone()))
        }
        ("POST", [domain, "verify"]) => {
            let path = format!("{all}/{}/verify", encode(domain));
            ("domain.verified", path, domain.to_string(), Some(json!({})))
        }
        ("PATCH", [domain]) => {
            let path = format!("{all}/{}", encode(domain));
            ("domain.updated", path, domain.to_string(), Some(body.clone()))
        }
        ("DELETE", [domain]) => {
            ("domain.removed", format!("{all}/{}", encode(domain)), domain.to_string(), None)
        }
        _ => return Err(nothing()),
    };
    studio.ask(method, &path, sent).await?;
    let mut said = body;
    said.as_object_mut().map(|fields| fields.remove("domain"));
    Ok((action, domain, said))
}

/// The organization's own log, fifty at a time. `next` is where the next fifty start.
pub async fn history(studio: &Studio, id: i64, query: &Asked) -> Result<Answer> {
    let before = asked(query, "before").and_then(|b| b.parse::<i64>().ok());
    let data = studio
        .rows(
            "SELECT jsonb_build_object('id', id, 'created_at', \
             created_at, 'actor', actor, 'actor_email', actor_email, 'action', action, \
             'target', target, 'data', data) FROM auth.org_audit WHERE org_id = $1 AND \
             ($2::bigint IS NULL OR id < $2) ORDER BY id DESC LIMIT 50",
            &[&id, &before],
        )
        .await?;
    let next = if data.len() == 50 { data.last().map(|l| l["id"].clone()) } else { None };
    Ok(json!({"data": data, "next": next}).into())
}

/// Changes the organization itself. Fields that are not in the list are not passed on.
pub async fn change(studio: &Studio, id: i64, slug: &str, body: Value) -> Result<Done> {
    let mut change = body.clone();
    if let Some(c) = change.as_object_mut() {
        c.retain(|k, _| {
            ["name", "metadata", "app_metadata", "max_members", "suspended", "require_mfa"]
                .contains(&k.as_str())
        });
    }
    studio.ask("PATCH", &format!("/auth/v1/manage/orgs/{id}"), Some(change)).await?;
    Ok((
        "org.updated",
        slug.into(),
        json!({"fields": body.as_object().map(|b| b.keys().cloned().collect::<Vec<_>>())}),
    ))
}
