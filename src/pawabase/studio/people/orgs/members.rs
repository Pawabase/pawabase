//! Who is in an organization, and with which role.
//!
//! An organization always has an owner. The two changes that could take the last one away lock the organization, do it, look, and take it back when nobody is
//! left, so two of them at the same time cannot both get through.

use crate::engine::{Error, Result};
use ax1s_db::{Sql, sql};
use serde_json::{Value, json};

use crate::studio::client::Studio;
use crate::studio::people::orgs::Done;
use crate::studio::people::orgs::settings::org_settings;
use crate::studio::request::text;

/// Whether an organization has members and none of them is an owner.
const NOBODY_LEFT: &str = "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id \
             = $1) AND NOT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = \
             'owner')";
/// The change would leave the organization without an owner.
fn refused() -> Error {
    Error::conflict("An organization needs an owner: make someone else one first.")
        .code("last_owner")
}

/// The role a page sent; `member` when it sent none.
pub fn asked_role(body: &Value) -> String {
    body["role"].as_str().filter(|role| !role.is_empty()).unwrap_or("member").to_owned()
}

/// Refuses a role this organization does not have, its own ones and the project's together.
pub async fn ensure_role(studio: &Studio, id: i64, key: &str) -> Result<()> {
    let roles = crate::auth::roles_of(studio.db(), &org_settings(studio).await?, id).await?;
    if roles.iter().any(|role| role.key == key) {
        return Ok(());
    }
    Err(Error::invalid(format!("There is no role called \"{key}\" in this organization.")))
}

/// Adds somebody who has an account here, when there is a seat.
pub async fn add(studio: &Studio, id: i64, body: Value) -> Result<Done> {
    let (email, role) = (text(&body, "email").trim().to_lowercase(), asked_role(&body));
    ensure_role(studio, id, &role).await?;
    let user: String = studio
        .db()
        .maybe_value(sql!("SELECT id FROM auth.users WHERE lower(email) = {email}"))
        .await?
        .ok_or_else(|| {
            Error::invalid(format!("Nobody here has the address {email}. Invite them instead."))
        })?;
    let full: bool = studio
        .db()
        .value(sql!(
            "SELECT o.max_members IS NOT NULL AND o.max_members <= \
             (SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id) FROM auth.orgs o \
             WHERE o.id = {id}"
        ))
        .await?;
    if full {
        return Err(Error::conflict("Every seat in this organization is taken.").code("seat_limit"));
    }
    if studio
        .db()
        .run(sql!(
            "INSERT INTO auth.org_members (org_id, user_id, role) VALUES \
             ({id}, {user}, {role}) ON CONFLICT DO NOTHING"
        ))
        .await?
        == 0
    {
        return Err(Error::conflict("They are a member already.").code("already_exists"));
    }
    Ok(("member.added", email, json!({"role": role})))
}

/// Gives a member another role.
pub async fn change(studio: &Studio, id: i64, user: &str, body: Value) -> Result<Done> {
    let role = asked_role(&body);
    ensure_role(studio, id, &role).await?;
    let db = studio.db();
    let tx = db.begin().await?;
    tx.run(sql!("SELECT 1 FROM auth.orgs WHERE id = {id} FOR UPDATE")).await?;
    if tx
        .run(sql!(
            "UPDATE auth.org_members SET role = {role} WHERE org_id = {id} AND user_id = {user}"
        ))
        .await?
        == 0
    {
        return Err(Error::not_found("They are not a member."));
    }
    if tx.value(Sql::numbered(NOBODY_LEFT, &[&id])).await? {
        return Err(refused());
    }
    tx.commit().await?;
    Ok(("member.role_changed", user.into(), json!({"role": role})))
}

/// Takes a member out.
pub async fn remove(studio: &Studio, id: i64, user: &str) -> Result<Done> {
    let db = studio.db();
    let tx = db.begin().await?;
    tx.run(sql!("SELECT 1 FROM auth.orgs WHERE id = {id} FOR UPDATE")).await?;
    if tx.run(sql!("DELETE FROM auth.org_members WHERE org_id = {id} AND user_id = {user}")).await?
        == 0
    {
        return Err(Error::not_found("They are not a member."));
    }
    if tx.value(Sql::numbered(NOBODY_LEFT, &[&id])).await? {
        return Err(refused());
    }
    tx.commit().await?;
    Ok(("member.removed", user.into(), json!({})))
}
