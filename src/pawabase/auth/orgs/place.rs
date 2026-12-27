//! Someone at work in one of their organizations: the start of every request under
//! `/auth/v1/orgs/{slug}`.
//!
//! Whatever counts owners or seats holds the organization's row while it does, so two changes at
//! once cannot both slip through.

use ax1s_db::{Db, Executor, Record, sql};
use std::sync::Arc;

use crate::engine::{Ctx, Error, Result, events::Events};
use serde_json::{Value, json};

use super::{
    access::{Access, Which},
    details::Details,
    roles::{Role, roles_of},
};
use crate::auth::{config, service::Svc, users::User};

/// Someone at work in one of their organizations.
pub struct Place {
    pub db: Db,
    pub settings: Arc<config::Settings>,
    pub user: User,
    pub access: Access,
}

impl Place {
    /// Whoever is not in it is told the same as when there is no such organization.
    pub async fn find(svc: &Svc, ctx: &Ctx, slug: &str) -> Result<Self> {
        let settings = svc.settings().await?;
        let db = &svc.app.db;
        let user = svc.me(db, ctx).await?;
        let access = Access::find(db, &settings.orgs, Which::Slug(slug), &user.id)
            .await?
            .ok_or_else(not_there)?;
        Ok(Self { db: db.clone(), settings, user, access })
    }

    /// As [`Place::find`], for someone who may work there now and is allowed `permission`.
    pub async fn enter(svc: &Svc, ctx: &Ctx, slug: &str, permission: Option<&str>) -> Result<Self> {
        let place = Self::find(svc, ctx, slug).await?;
        place.access.usable(&ctx.user()?.aal)?;
        if let Some(needed) = permission
            && !place.access.can(needed)
        {
            return Err(Error::forbidden("Your role here does not allow that.")
                .code("org_permission_needed")
                .details(json!({"permission": needed})));
        }
        Ok(place)
    }

    /// The organization's id.
    pub fn id(&self) -> i64 {
        self.access.org.id
    }

    /// The roles there are here, for giving someone one.
    pub async fn roles(&self) -> Result<Vec<Role>> {
        roles_of(&self.db, &self.settings.orgs, self.id()).await
    }
}

/// The answer to whoever is not a member. It is the same when there is no such organization.
pub fn not_there() -> Error {
    Error::not_found("You are not in that organization.").code("org_not_found")
}

/// Holds the organization, and reads again what the person may do: it may have changed while
/// waiting.
pub async fn hold(
    db: &dyn Executor,
    settings: &config::Settings,
    access: &Access,
    user: &User,
) -> Result<Access> {
    db.maybe::<Record>(sql!("SELECT 1 FROM auth.orgs WHERE id = {access.org.id} FOR UPDATE"))
        .await?
        .ok_or_else(not_there)?;
    let now = Access::find(db, &settings.orgs, Which::Id(access.org.id), &user.id)
        .await?
        .ok_or_else(not_there)?;
    if now.role != access.role || now.permissions != access.permissions {
        return Err(Error::conflict("Your role here just changed. Try again.").code("try_again"));
    }
    Ok(now)
}

/// Writes down what happened, for the organization and for the project's functions.
pub async fn note(
    db: &dyn Executor,
    org: &Details,
    user: &User,
    action: &str,
    target: Option<&str>,
    data: Value,
) -> Result<()> {
    db.run(sql!(
        "INSERT INTO auth.org_audit (org_id, action, actor, actor_email, target, \
                data) VALUES ({org.id}, {action}, {user.id}, {user.email}, {target}, {data})"
    ))
    .await?;
    Events::emit(
        db,
        &format!("auth.org.{action}"),
        &json!({"org_id": org.id, "org": org.slug, "target": target, "details": data}),
        Some(&user.id),
        0,
    )
    .await?;
    Ok(())
}
