//! Organizations, for whoever runs the project.

use axum::{
    Json,
    extract::{Path, Query},
    http::StatusCode,
};
use chrono::{DateTime, Utc};
use kernel::{Admin, Error, Result, app::audit, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;

use crate::{
    orgs::{COLUMNS, Details},
    routes::manage::list::listed,
    service::{Body, Paging, Svc, like, title, unprocessable},
    users,
};

/// How many members an organization has.
const MEMBERS: &str = "(SELECT count(*) FROM auth.org_members m WHERE m.org_id = o.id)";

/// One organization, with how many members it has.
fn org_view(row: &Row) -> Value {
    let mut view = Details::read(row).view();
    view["members"] = json!(row.get::<_, i64>(9));
    view
}

/// The answer when there is no such organization.
fn no_org() -> Error {
    Error::not_found("There is no such organization.")
}

/// What the list can be narrowed down to.
#[derive(Deserialize)]
pub struct FindOrgs {
    q: Option<String>,
    suspended: Option<bool>,
    #[serde(flatten)]
    paging: Paging,
}

/// `GET /auth/v1/manage/orgs`: a page of them, newest first.
pub async fn list_orgs(svc: Svc, _: Admin, Query(find): Query<FindOrgs>) -> Result<Json<Value>> {
    let (page, per_page) = find.paging.read();
    let q = find.q.as_deref().filter(|q| !q.is_empty()).map(like);
    let which = "WHERE ($1::text IS NULL OR o.slug ILIKE $1 OR o.name ILIKE $1) \
        AND ($2::bool IS NULL OR (o.suspended_at IS NOT NULL) = $2)";
    let client = svc.app.db().await?;
    let total: i64 = client
        .query_one(
            &format!("SELECT count(*) FROM auth.orgs o {which}"),
            &[&q, &find.suspended],
        )
        .await?
        .get(0);
    let rows = client
        .query(
            &format!(
                "SELECT {COLUMNS}, {MEMBERS} FROM auth.orgs o {which} \
                    ORDER BY o.id DESC LIMIT $3 OFFSET $4"
            ),
            &[&q, &find.suspended, &per_page, &((page - 1) * per_page)],
        )
        .await?;
    Ok(listed(
        rows.iter().map(org_view).collect(),
        page,
        per_page,
        total,
    ))
}

/// `GET /auth/v1/manage/orgs/{id}`: one of them, with its first 200 members.
pub async fn read_org(svc: Svc, _: Admin, Path(id): Path<i64>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let mut view = org_view(
        &client
            .query_opt(
                &format!("SELECT {COLUMNS}, {MEMBERS} FROM auth.orgs o WHERE o.id = $1"),
                &[&id],
            )
            .await?
            .ok_or_else(no_org)?,
    );
    view["people"] = json!(
        client
            .query(
                "SELECT u.id, u.email, u.name, m.role, m.joined_at \
                    FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id \
                    WHERE m.org_id = $1 ORDER BY m.joined_at \
                    LIMIT 200",
                &[&id]
            )
            .await?
            .iter()
            .map(|row| json!({
                "user_id": row.get::<_, String>(0),
                "email": row.get::<_, Option<String>>(1),
                "name": row.get::<_, String>(2),
                "role": row.get::<_, String>(3),
                "joined_at": row.get::<_, DateTime<Utc>>(4),
            }))
            .collect::<Vec<_>>()
    );
    Ok(Json(view))
}

/// What changes. A `max_members` of null takes the limit away.
#[derive(Deserialize)]
pub struct OrgChange {
    name: Option<String>,
    metadata: Option<Value>,
    app_metadata: Option<Value>,
    #[serde(default, deserialize_with = "crate::service::sent")]
    max_members: Option<Option<i32>>,
    suspended: Option<bool>,
    require_mfa: Option<bool>,
}

/// `PATCH /auth/v1/manage/orgs/{id}`: changes, suspends or limits one.
pub async fn change_org(
    svc: Svc,
    ctx: Admin,
    Path(id): Path<i64>,
    Body(change): Body<OrgChange>,
) -> Result<Json<Value>> {
    let name = change.name.as_deref().map(title).transpose()?;
    for data in [&change.metadata, &change.app_metadata]
        .into_iter()
        .flatten()
    {
        users::metadata(data)?;
    }
    if change.max_members.flatten().is_some_and(|m| m < 1) {
        return Err(unprocessable(
            "max_members is at least 1, or null for no limit.",
        ));
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            &format!(
                "UPDATE auth.orgs o SET name = coalesce($2, name), metadata = coalesce($3, \
                    metadata), app_metadata = coalesce($4, app_metadata), \
                    max_members = CASE WHEN $5 THEN $6 ELSE max_members END, \
                    suspended_at = CASE $7::bool WHEN true THEN coalesce(suspended_at, \
                    now()) WHEN false THEN NULL ELSE suspended_at END, require_mfa = coalesce($8, \
                    require_mfa) WHERE id = $1 RETURNING {COLUMNS}, {MEMBERS}"
            ),
            &[
                &id,
                &name,
                &change.metadata,
                &change.app_metadata,
                &change.max_members.is_some(),
                &change.max_members.flatten(),
                &change.suspended,
                &change.require_mfa,
            ],
        )
        .await?
        .ok_or_else(no_org)?;
    audit(
        &tx,
        &ctx,
        "org.changed",
        &id.to_string(),
        json!({
            "name": name,
            "max_members": change.max_members,
            "suspended": change.suspended,
            "require_mfa": change.require_mfa,
            "app_metadata": change.app_metadata.is_some(),
        }),
    )
    .await?;
    tx.commit().await?;
    Ok(Json(org_view(&row)))
}

/// `DELETE /auth/v1/manage/orgs/{id}`: deletes one, with everything in it.
pub async fn delete_org(svc: Svc, ctx: Admin, Path(id): Path<i64>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let slug: String = tx
        .query_opt("DELETE FROM auth.orgs WHERE id = $1 RETURNING slug", &[&id])
        .await?
        .ok_or_else(no_org)?
        .get(0);
    audit(
        &tx,
        &ctx,
        "org.deleted",
        &id.to_string(),
        json!({"slug": slug}),
    )
    .await?;
    Events::emit(
        &tx,
        "auth.org.deleted",
        &json!({"org_id": id, "org": slug}),
        ctx.actor(),
        0,
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}
