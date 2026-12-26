//! Roles, and what they can allow.

use axum::{Json, extract::Path, http::StatusCode};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    orgs::{self, Place, check_permissions, hold, note, project_roles, role_key, roles_of},
    service::{Body, Svc, title},
};

/// `GET /auth/v1/orgs/{slug}/roles`: every role, with how many members have it.
pub async fn roles(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, None).await?;
    let counts: std::collections::HashMap<String, i64> = place
        .client
        .query(
            "SELECT role, count(*) FROM auth.org_members WHERE org_id = $1 GROUP BY 1",
            &[&place.id()],
        )
        .await?
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect();
    let data: Vec<Value> = place
        .roles()
        .await?
        .iter()
        .map(|r| {
            let mut view = r.view();
            view["members"] = json!(counts.get(&r.key).unwrap_or(&0));
            view
        })
        .collect();
    Ok(Json(json!({"data": data})))
}

/// `GET /auth/v1/orgs/{slug}/permissions`: what a role can allow.
pub async fn permissions(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, None).await?;
    let data: Vec<Value> = orgs::catalog(&place.settings.orgs)
        .iter()
        .map(|(key, description)| {
            json!({
                "key": key,
                "description": description,
                "system": key.starts_with("org:"),
            })
        })
        .collect();
    Ok(Json(json!({"data": data})))
}

/// A role as it is sent.
#[derive(Deserialize)]
pub struct Role {
    name: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    permissions: Vec<String>,
}

/// `PUT /auth/v1/orgs/{slug}/roles/{key}`: makes or changes one of the organization's own.
///
/// Nobody can put more in a role than they may do themselves, or change one that allows more.
pub async fn save_role(
    svc: Svc,
    ctx: Ctx,
    Path((slug, key)): Path<(String, String)>,
    Body(sent): Body<Role>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:roles.manage")).await?;
    let orgs = &place.settings.orgs;
    if !orgs.custom_roles {
        return Err(
            Error::forbidden("Organizations cannot make roles of their own here.")
                .code("custom_roles_disabled"),
        );
    }
    role_key(&key)?;
    if project_roles(orgs).iter().any(|r| r.key == key) {
        return Err(Error::conflict(
            "Every organization has that role; it cannot be changed here.",
        )
        .code("role_not_editable"));
    }
    let new = orgs::Role {
        key: key.clone(),
        name: title(&sent.name)?,
        description: sent.description.chars().take(500).collect(),
        permissions: check_permissions(orgs, &sent.permissions)?,
        source: "organization",
    };
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let here = roles_of(&tx, orgs, access.org.id).await?;
    access.may_give(orgs, &new)?;
    match here.iter().find(|r| r.key == key) {
        Some(old) => access.may_give(orgs, old)?,
        None => {
            if here.iter().filter(|r| r.source == "organization").count() as i64
                >= orgs.max_custom_roles
            {
                return Err(Error::conflict(format!(
                    "An organization has at most {} roles of its own.",
                    orgs.max_custom_roles
                ))
                .code("role_limit"));
            }
        }
    }
    tx.execute(
        "INSERT INTO auth.org_roles (org_id, key, name, description, permissions) \
            VALUES ($1, $2, $3, $4, $5) ON CONFLICT (org_id, key) \
            DO UPDATE SET name = excluded.name, description = excluded.description, \
            permissions = excluded.permissions",
        &[
            &access.org.id,
            &key,
            &new.name,
            &new.description,
            &new.permissions,
        ],
    )
    .await?;
    note(
        &tx,
        &access.org,
        &place.user,
        "role_saved",
        Some(&key),
        json!({"permissions": new.permissions}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(new.view()))
}

/// `DELETE /auth/v1/orgs/{slug}/roles/{key}`: deletes one that nobody has.
pub async fn delete_role(
    svc: Svc,
    ctx: Ctx,
    Path((slug, key)): Path<(String, String)>,
) -> Result<StatusCode> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:roles.manage")).await?;
    let tx = place.client.transaction().await?;
    let access = hold(&tx, &place.settings, &place.access, &place.user).await?;
    let here = roles_of(&tx, &place.settings.orgs, access.org.id).await?;
    let old = here
        .iter()
        .find(|r| r.key == key && r.source == "organization")
        .ok_or_else(|| Error::not_found("This organization has no such role of its own."))?;
    access.may_give(&place.settings.orgs, old)?;
    let used: bool = tx
        .query_one(
            "SELECT EXISTS (SELECT 1 FROM auth.org_members WHERE org_id = $1 AND role = \
                $2) OR EXISTS (SELECT 1 FROM auth.org_teams WHERE org_id = $1 AND role = $2) \
                OR EXISTS (SELECT 1 FROM auth.org_invitations WHERE org_id = $1 AND role = $2 \
                AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now())",
            &[&access.org.id, &key],
        )
        .await?
        .get(0);
    if used {
        return Err(Error::conflict(
            "Someone has this role, or is invited with it: give them another one first.",
        )
        .code("role_in_use"));
    }
    tx.execute(
        "DELETE FROM auth.org_roles WHERE org_id = $1 AND key = $2",
        &[&access.org.id, &key],
    )
    .await?;
    note(
        &tx,
        &access.org,
        &place.user,
        "role_deleted",
        Some(&key),
        json!({}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
