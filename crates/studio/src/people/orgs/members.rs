//! Who is in an organization, and with which role.
//!
//! An organization always has an owner. The two changes that could take the last one away lock the organization, do it, look, and take it back when nobody is
//! left, so two of them at the same time cannot both get through.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::people::orgs::Done;
use crate::people::orgs::settings::org_settings;
use crate::request::text;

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
    body["role"]
        .as_str()
        .filter(|role| !role.is_empty())
        .unwrap_or("member")
        .to_owned()
}

/// Refuses a role this organization does not have, its own ones and the project's together.
pub async fn ensure_role(studio: &Studio, id: i64, key: &str) -> Result<()> {
    let roles = auth::roles_of(&studio.db().await?, &org_settings(studio).await?, id).await?;
    if roles.iter().any(|role| role.key == key) {
        return Ok(());
    }
    Err(Error::invalid(format!(
        "There is no role called \"{key}\" in this organization."
    )))
}

/// Adds somebody who has an account here, when there is a seat.
pub async fn add(studio: &Studio, id: i64, body: Value) -> Result<Done> {
    let (email, role) = (
        text(&body, "email").trim().to_lowercase(),
        asked_role(&body),
    );
    ensure_role(studio, id, &role).await?;
    let user: String = studio
        .db()
        .await?
        .query_opt(
            "SELECT id FROM auth.users WHERE lower(email) = $1",
            &[&email],
        )
        .await?
        .map(|r| r.get(0))
        .ok_or_else(|| {
            Error::invalid(format!(
                "Nobody here has the address {email}. Invite them instead."
            ))
        })?;
    let full: bool = studio
        .db()
        .await?
        .query_one(
            "SELECT o.max_members IS NOT NULL AND o.max_members <= \
             (SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id) FROM auth.orgs o \
             WHERE o.id = $1",
            &[&id],
        )
        .await?
        .get(0);
    if full {
        return Err(Error::conflict("Every seat in this organization is taken.").code("seat_limit"));
    }
    if studio
        .db()
        .await?
        .execute(
            "INSERT INTO auth.org_members (org_id, user_id, role) VALUES \
             ($1, $2, $3) ON CONFLICT DO NOTHING",
            &[&id, &user, &role],
        )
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
    let mut client = studio.db().await?;
    let tx = client.transaction().await?;
    tx.execute("SELECT 1 FROM auth.orgs WHERE id = $1 FOR UPDATE", &[&id])
        .await?;
    if tx
        .execute(
            "UPDATE auth.org_members SET role = $3 WHERE org_id = $1 AND user_id = $2",
            &[&id, &user, &role],
        )
        .await?
        == 0
    {
        return Err(Error::not_found("They are not a member."));
    }
    if tx.query_one(NOBODY_LEFT, &[&id]).await?.get(0) {
        return Err(refused());
    }
    tx.commit().await?;
    Ok(("member.role_changed", user.into(), json!({"role": role})))
}

/// Takes a member out.
pub async fn remove(studio: &Studio, id: i64, user: &str) -> Result<Done> {
    let mut client = studio.db().await?;
    let tx = client.transaction().await?;
    tx.execute("SELECT 1 FROM auth.orgs WHERE id = $1 FOR UPDATE", &[&id])
        .await?;
    if tx
        .execute(
            "DELETE FROM auth.org_members WHERE org_id = $1 AND user_id = $2",
            &[&id, &user],
        )
        .await?
        == 0
    {
        return Err(Error::not_found("They are not a member."));
    }
    if tx.query_one(NOBODY_LEFT, &[&id]).await?.get(0) {
        return Err(refused());
    }
    tx.commit().await?;
    Ok(("member.removed", user.into(), json!({})))
}
