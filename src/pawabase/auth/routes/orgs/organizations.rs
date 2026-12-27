//! Organizations themselves.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result, events::Events};
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Status, delete, get, patch, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    orgs::{Access, COLUMNS, Details, OWNER, Place, Which, check_slug, hold, not_there, note},
    service::{Body, Svc, title},
    users,
};

/// `GET /auth/v1/orgs`: the ones someone is in.
#[get("/auth/v1/orgs")]
pub async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    let mut data = Vec::new();
    for row in db
        .all::<Record>(sql!(
            "SELECT m.org_id FROM auth.org_members m \
                JOIN auth.orgs o ON o.id = m.org_id \
                WHERE m.user_id = {user.id} ORDER BY o.name, o.id \
                LIMIT 200"
        ))
        .await?
    {
        if let Some(access) =
            Access::find(db, &settings.orgs, Which::Id(row.get(0)), &user.id).await?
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
#[post("/auth/v1/orgs")]
pub async fn create(svc: Svc, ctx: Ctx, Body(sent): Body<New>) -> Result<(Status, Json<Value>)> {
    let settings = svc.settings().await?;
    if !settings.orgs.create {
        return Err(Error::forbidden("Only the project's own servers make organizations here.")
            .code("org_creation_disabled"));
    }
    check_slug(&sent.slug)?;
    let (name, metadata) = (title(&sent.name)?, sent.metadata.unwrap_or_else(|| json!({})));
    users::metadata(&metadata)?;
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    if user.anonymous {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    let tx = db.begin().await?;
    tx.one::<Record>(sql!("SELECT 1 FROM auth.users WHERE id = {user.id} FOR UPDATE")).await?;
    let made: i64 =
        tx.value(sql!("SELECT count(*) FROM auth.orgs WHERE created_by = {user.id}")).await?;
    if made >= settings.orgs.max_per_user {
        return Err(Error::conflict(format!(
            "You can make at most {} organizations.",
            settings.orgs.max_per_user
        ))
        .code("org_limit"));
    }
    let row = tx
        .maybe::<Record>(Sql::numbered(
            format!(
                "INSERT INTO auth.orgs AS o (slug, name, metadata, created_by) \
                    VALUES ($1, $2, $3, $4) ON CONFLICT (slug) DO NOTHING \
                    RETURNING {COLUMNS}"
            ),
            &[&sent.slug, &name, &metadata, &user.id],
        ))
        .await?
        .ok_or_else(|| {
            Error::conflict("That slug is taken.")
                .code("slug_taken")
                .details(json!([{"field": "slug", "message": "is taken"}]))
        })?;
    let org = Details::read(&row);
    tx.run(sql!(
        "INSERT INTO auth.org_members (org_id, user_id, role) VALUES ({org.id}, {user.id}, {OWNER})"
    ))
    .await?;
    note(&tx, &org, &user, "created", None, json!({"name": name})).await?;
    let access = Access::find(&tx, &settings.orgs, Which::Id(org.id), &user.id)
        .await?
        .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((Status::CREATED, Json(access.view())))
}

/// `GET /auth/v1/orgs/{slug}`: one of them, with what the reader may do in it.
#[get("/auth/v1/orgs/{slug}")]
pub async fn read(svc: Svc, ctx: Ctx, slug: String) -> Result<Json<Value>> {
    Ok(Json(Place::enter(&svc, &ctx, &slug, None).await?.access.view()))
}

/// What can be changed.
#[derive(Deserialize)]
pub struct Change {
    name: Option<String>,
    metadata: Option<Value>,
}

/// `PATCH /auth/v1/orgs/{slug}`: changes its name or data.
#[patch("/auth/v1/orgs/{slug}")]
pub async fn update(
    svc: Svc,
    ctx: Ctx,
    slug: String,
    Body(sent): Body<Change>,
) -> Result<Json<Value>> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:update")).await?;
    let name = sent.name.as_deref().map(title).transpose()?;
    if let Some(metadata) = &sent.metadata {
        users::metadata(metadata)?;
    }
    let tx = place.db.begin().await?;
    tx.run(sql!(
        "UPDATE auth.orgs SET name = coalesce({name}, name), metadata = coalesce({sent.metadata}, \
            metadata) WHERE id = {place.access.org.id}"
    ))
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
    let access =
        Access::find(&tx, &place.settings.orgs, Which::Id(place.access.org.id), &place.user.id)
            .await?
            .ok_or_else(not_there)?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(access.view()))
}

/// `DELETE /auth/v1/orgs/{slug}`: deletes it, with everything in it.
#[delete("/auth/v1/orgs/{slug}")]
pub async fn remove(svc: Svc, ctx: Ctx, slug: String) -> Result<Status> {
    let mut place = Place::enter(&svc, &ctx, &slug, Some("org:delete")).await?;
    svc.second_step(&ctx, &place.user)?;
    let tx = place.db.begin().await?;
    hold(&tx, &place.settings, &place.access, &place.user).await?;
    tx.run(sql!("DELETE FROM auth.orgs WHERE id = {place.access.org.id}")).await?;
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
    Ok(Status::NO_CONTENT)
}
