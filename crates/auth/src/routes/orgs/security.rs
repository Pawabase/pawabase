//! How members must sign in, and what happened.

use axum::{
    Json,
    extract::{Path, Query},
};
use chrono::{DateTime, Utc};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    orgs::{self, Place, note},
    service::{Body, Svc},
};

/// Whether every member needs a second step.
#[derive(Deserialize)]
pub struct Security {
    require_mfa: bool,
}

/// `PATCH /auth/v1/orgs/{slug}/security`: changes that.
pub async fn security(
    svc: Svc,
    ctx: Ctx,
    Path(slug): Path<String>,
    Body(sent): Body<Security>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:security.manage")).await?;
    // whoever turns it on without a second step of their own locks themselves out
    if sent.require_mfa && ctx.user()?.aal != "aal2" {
        return Err(Error::conflict("Sign in with your own second step first.").code("mfa_needed"));
    }
    let tx = place.client.transaction().await?;
    tx.execute(
        "UPDATE auth.orgs SET require_mfa = $2 WHERE id = $1",
        &[&place.access.org.id, &sent.require_mfa],
    )
    .await?;
    note(
        &tx,
        &place.access.org,
        &place.user,
        "security_changed",
        None,
        json!({"require_mfa": sent.require_mfa}),
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"require_mfa": sent.require_mfa})))
}

/// What the list can be narrowed down to.
#[derive(Deserialize)]
pub struct Audit {
    limit: Option<i64>,
    before: Option<i64>,
    action: Option<String>,
}

/// `GET /auth/v1/orgs/{slug}/audit`: what happened, newest first. `next` is the `before` of the
/// page after it.
pub async fn audit(
    svc: Svc,
    ctx: Ctx,
    Path(slug): Path<String>,
    Query(find): Query<Audit>,
) -> Result<Json<Value>> {
    let place = Place::enter(&svc, &ctx, &slug, Some(orgs::AUDIT.0)).await?;
    let limit = find.limit.unwrap_or(50).clamp(1, 200);
    let rows = place
        .client
        .query(
            "SELECT id, action, actor, actor_email, target, data, created_at \
                FROM auth.org_audit WHERE org_id = $1 \
                AND id < $2 AND ($3::text IS NULL OR action = $3) \
                ORDER BY id DESC LIMIT $4",
            &[
                &place.id(),
                &find.before.unwrap_or(i64::MAX),
                &find.action,
                &limit,
            ],
        )
        .await?;
    let next = (rows.len() as i64 == limit)
        .then(|| rows.last().map(|row| row.get::<_, i64>(0).to_string()))
        .flatten();
    let data: Vec<Value> = rows
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, i64>(0).to_string(),
                "action": row.get::<_, String>(1),
                "actor": row.get::<_, Option<String>>(2),
                "actor_email": row.get::<_, Option<String>>(3),
                "target": row.get::<_, Option<String>>(4),
                "data": row.get::<_, Value>(5),
                "created_at": row.get::<_, DateTime<Utc>>(6),
            })
        })
        .collect();
    Ok(Json(json!({"next": next, "data": data})))
}
