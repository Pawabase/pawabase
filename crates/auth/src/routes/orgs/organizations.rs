//! Organizations themselves.

use axum::{Json, extract::Path, http::StatusCode};
use kernel::{Ctx, Error, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    orgs::{Access, COLUMNS, Details, OWNER, Place, Which, check_slug, hold, not_there, note},
    service::{Body, Svc, title},
    users,
};

/// `GET /auth/v1/orgs`: the ones someone is in.
pub async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let mut data = Vec::new();
    for row in client
        .query(
            "SELECT m.org_id FROM auth.org_members m \
                JOIN auth.orgs o ON o.id = m.org_id \
                WHERE m.user_id = $1 ORDER BY o.name, o.id \
                LIMIT 200",
            &[&user.id],
        )
        .await?
    {
        if let Some(access) =
            Access::find(&client, &settings.orgs, Which::Id(row.get(0)), &user.id).await?
        {
            data.push(access.view());
        }
    }
    Ok(Json(json!({"data": data})))
}

/// What a new one needs.
#[derive(Deserialize)]
pub struct New {
    slug: String,
    name: String,
    metadata: Option<Value>,
}

/// `POST /auth/v1/orgs`: makes one; whoever does is its owner.
pub async fn create(
    svc: Svc,
    ctx: Ctx,
    Body(sent): Body<New>,
) -> Result<(StatusCode, Json<Value>)> {
    let settings = svc.settings().await?;
    if !settings.orgs.create {
        return Err(
            Error::forbidden("Only the project's own servers make organizations here.")
                .code("org_creation_disabled"),
        );
    }
    check_slug(&sent.slug)?;
    let (name, metadata) = (
        title(&sent.name)?,
        sent.metadata.unwrap_or_else(|| json!({})),
    );
    users::metadata(&metadata)?;
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if user.anonymous {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    let tx = client.transaction().await?;
    tx.query_one(
        "SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE",
        &[&user.id],
    )
    .await?;
    let made: i64 = tx
        .query_one(
            "SELECT count(*) FROM auth.orgs WHERE created_by = $1",
            &[&user.id],
        )
        .await?
        .get(0);
    if made >= settings.orgs.max_per_user {
        return Err(Error::conflict(format!(
            "You can make at most {} organizations.",
            settings.orgs.max_per_user
        ))
        .code("org_limit"));
    }
    let row = tx
        .query_opt(
            &format!(
                "INSERT INTO auth.orgs AS o (slug, name, metadata, created_by) \
                    VALUES ($1, $2, $3, $4) ON CONFLICT (slug) DO NOTHING \
                    RETURNING {COLUMNS}"
            ),
            &[&sent.slug, &name, &metadata, &user.id],
        )
        .await?
        .ok_or_else(|| {
            Error::conflict("That slug is taken.")
                .code("slug_taken")
                .details(json!([{"field": "slug", "message": "is taken"}]))
        })?;
    let org = Details::read(&row);
    tx.execute(
        "INSERT INTO auth.org_members (org_id, user_id, role) VALUES ($1, $2, $3)",
        &[&org.id, &user.id, &OWNER],
    )
    .await?;
    note(&tx, &org, &user, "created", None, json!({"name": name})).await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id)
        .await?
        .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(access.view())))
}

/// `GET /auth/v1/orgs/{slug}`: one of them, with what the reader may do in it.
pub async fn read(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<Json<Value>> {
    Ok(Json(
        Place::enter(&svc, &ctx, &slug, None).await?.access.view(),
    ))
}

/// What can be changed.
#[derive(Deserialize)]
pub struct Change {
    name: Option<String>,
    metadata: Option<Value>,
}

/// `PATCH /auth/v1/orgs/{slug}`: changes its name or data.
pub async fn update(
    svc: Svc,
    ctx: Ctx,
    Path(slug): Path<String>,
    Body(sent): Body<Change>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:update")).await?;
    let name = sent.name.as_deref().map(title).transpose()?;
    if let Some(metadata) = &sent.metadata {
        users::metadata(metadata)?;
    }
    let tx = place.client.transaction().await?;
    tx.execute(
        "UPDATE auth.orgs SET name = coalesce($2, name), metadata = coalesce($3, \
            metadata) WHERE id = $1",
        &[&place.access.org.id, &name, &sent.metadata],
    )
    .await?;
    note(
        &tx,
        &place.access.org,
        &place.user,
        "updated",
        None,
        json!({"name": name, "metadata": sent.metadata.is_some()}),
    )
    .await?;
    let access = Access::find(
        &tx,
        &place.settings.orgs,
        Which::Id(place.access.org.id),
        &place.user.id,
    )
    .await?
    .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}

/// `DELETE /auth/v1/orgs/{slug}`: deletes it, with everything in it.
pub async fn delete(svc: Svc, ctx: Ctx, Path(slug): Path<String>) -> Result<StatusCode> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:delete")).await?;
    svc.second_step(&ctx, &place.user)?;
    let tx = place.client.transaction().await?;
    hold(&tx, &place.settings, &place.access, &place.user).await?;
    tx.execute(
        "DELETE FROM auth.orgs WHERE id = $1",
        &[&place.access.org.id],
    )
    .await?;
    Events::emit(
        &tx,
        "auth.org.deleted",
        &json!({"org_id": place.access.org.id, "org": place.access.org.slug}),
        Some(&place.user.id),
        0,
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
