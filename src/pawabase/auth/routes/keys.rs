//! One's own API keys.

use ax1s_http::{Status, delete, get, post};
use serde_json::{Value, json};

use crate::auth::{
    history::{self, Entry},
    keys::{self, Limits, New, Owner},
    orgs::{Access, Which},
    service::{Body, Svc, unprocessable},
};
use crate::engine::{Ctx, Error, Json, Result, events::Events};

/// `GET /auth/v1/user/api-keys`: one's own that were not taken back.
#[get("/auth/v1/user/api-keys")]
pub async fn my_keys(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    let data = keys::list(db, "k.user_id = $1 AND k.revoked_at IS NULL", &user.id, 200).await?;
    Ok(Json(json!({"data": data})))
}

/// `POST /auth/v1/user/api-keys`: makes one. The key is in the answer, and nowhere after that.
#[post("/auth/v1/user/api-keys")]
pub async fn make_key(svc: Svc, ctx: Ctx, Body(new): Body<New>) -> Result<(Status, Json<Value>)> {
    svc.slow(&ctx, "key", 20)?;
    let settings = svc.settings().await?;
    let rules = &settings.api_keys;
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    if !rules.enabled {
        return Err(Error::forbidden("API keys are turned off.").code("api_keys_disabled"));
    }
    if user.anonymous {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    svc.second_step(&ctx, &user)?;
    if !rules.scoped && !new.scopes.is_empty() {
        return Err(unprocessable("Keys cannot be limited to some permissions here."));
    }
    let org = match new.org.as_deref().filter(|o| !o.is_empty()) {
        None => None,
        Some(slug) => Some(
            Access::find(db, &settings.orgs, Which::Slug(slug), &user.id)
                .await?
                .ok_or_else(|| unprocessable("You are not in that organization."))?
                .org
                .id,
        ),
    };
    let tx = db.begin().await?;
    let limits = Limits { keys: rules.max_per_user, days: rules.max_days };
    let made = new.make(&tx, Owner::Person(&user.id), org, limits).await?;
    history::note(&tx, &ctx, true, Entry::of("api_key_made", "account", &user)).await?;
    let about = json!({"user_id": user.id, "key_id": made["id"]});
    Events::emit(&tx, "auth.user.api_key_created", &about, Some(&user.id), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((Status::CREATED, Json(made)))
}

/// `DELETE /auth/v1/user/api-keys/{id}`: takes one back.
#[delete("/auth/v1/user/api-keys/{id}")]
pub async fn revoke_key(svc: Svc, ctx: Ctx, id: String) -> Result<Status> {
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    keys::revoke(db, &id, "user_id = $2", &user.id).await?;
    history::note(db, &ctx, true, Entry::of("api_key_revoked", "account", &user)).await?;
    svc.keys_changed().await?;
    Ok(Status::NO_CONTENT)
}
