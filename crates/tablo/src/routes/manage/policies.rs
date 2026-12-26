//! `/rest/v1/manage/policies`: policies with a name of their own.

use std::{collections::HashMap, sync::Arc};

use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use chrono::{DateTime, Utc};
use kernel::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    catalog::Rule,
    policy::Cond,
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::policies::{
    check::{check_condition, mentions},
    uses::{places_elsewhere, tables_and_places_using},
};

/// Names that mean something already.
const BUILT_IN_POLICIES: [&str; 4] = ["public", "authenticated", "owner", "service"];

/// A policy as it is sent. A change names only what changes.
#[derive(Deserialize)]
pub struct PolicyRequest {
    name: Option<String>,
    condition: Option<Value>,
    description: Option<String>,
}

/// `GET /policies`: all of them, each with where it is used.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(query): Query<HashMap<String, String>>,
) -> Result<Json<Value>> {
    let q = query.get("q").map(|q| q.to_lowercase()).unwrap_or_default();
    let client = app.db().await?;
    let rows = client
        .query(
            "SELECT name, condition, description, updated_at FROM \
             pb.policies ORDER BY name",
            &[],
        )
        .await?;
    let elsewhere = places_elsewhere(&app).await?;
    let conditions: Vec<(String, Value)> = rows.iter().map(|r| (r.get(0), r.get(1))).collect();
    let data: Vec<Value> = rows
        .iter()
        .filter(|r| r.get::<_, String>(0).to_lowercase().contains(&q))
        .map(|r| {
            let name: String = r.get(0);
            let mut uses = tables_and_places_using(&app, &elsewhere, &name);
            uses.extend(
                conditions
                    .iter()
                    .filter(|(other, c)| *other != name && mentions(c, &name))
                    .map(|(other, _)| format!("policy:{other}")),
            );
            json!({
                "name": name,
                "condition": r.get::<_, Value>(1),
                "description": r.get::<_, String>(2),
                "updated_at": r.get::<_, DateTime<Utc>>(3),
                "used_by": uses,
            })
        })
        .collect();
    Ok(Json(
        json!({"total": data.len(), "page": 1, "per_page": data.len(), "data": data}),
    ))
}

/// `POST /policies`: makes a policy.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(body): Json<PolicyRequest>,
) -> Result<(StatusCode, Json<Value>)> {
    let name = body
        .name
        .ok_or_else(|| Error::invalid("A policy needs a name."))?;
    let condition = body
        .condition
        .ok_or_else(|| Error::invalid("A policy needs a condition."))?;
    let fits = !name.is_empty()
        && name.len() <= 63
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "_-.:".contains(c))
        && name.starts_with(|c: char| c.is_ascii_alphabetic());
    if !fits || BUILT_IN_POLICIES.contains(&name.as_str()) {
        return Err(Error::invalid(format!(
            "\"{name}\" cannot be a policy's name."
        )));
    }
    check_condition(&app, &name, &condition)?;
    let made = app
        .db()
        .await?
        .execute(
            "INSERT INTO pb.policies (name, condition, description) VALUES \
             ($1, $2, $3) ON CONFLICT (name) DO NOTHING",
            &[
                &name,
                &condition,
                &body.description.clone().unwrap_or_default(),
            ],
        )
        .await?;
    if made == 0 {
        return Err(
            Error::conflict(format!("There is a policy called \"{name}\" already."))
                .code("already_exists"),
        );
    }
    app.changed(Changed::Catalog).await?;
    audit(
        &app.db().await?,
        &ctx,
        "policy.created",
        &name,
        condition.clone(),
    )
    .await?;
    Ok((
        StatusCode::CREATED,
        Json(json!({
            "name": name,
            "condition": condition,
            "description": body.description.unwrap_or_default(),
            "used_by": [],
        })),
    ))
}

/// `PATCH /policies/{name}`: changes a policy. It holds at once everywhere it is used, so every
/// table that uses it is checked first.
pub async fn change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
    Json(body): Json<PolicyRequest>,
) -> Result<Json<Value>> {
    if body.name.as_ref().is_some_and(|n| *n != name) {
        return Err(Error::invalid(
            "A policy keeps its name: tables, buckets and channels know it by that.",
        ));
    }
    if let Some(condition) = &body.condition {
        check_condition(&app, &name, condition)?;
        // the tables that use it must have the fields it looks at now
        let mut all = app.catalog().policies.clone();
        all.insert(name.clone(), Cond::read(condition)?);
        for table in app.catalog().tables.values() {
            for rule in table.settings.operations.values() {
                let Rule::Policy(p) = rule else { continue };
                if !mentions(p, &name) {
                    continue;
                }
                for f in Cond::read(p)?.fields(&all)? {
                    if table.column(&f).is_none() {
                        return Err(Error::conflict(format!(
                            "{} uses this policy and has no field called \"{f}\".",
                            table.name
                        ))
                        .code("unknown_field"));
                    }
                }
            }
        }
    }
    let row = app
        .db()
        .await?
        .query_opt(
            "UPDATE pb.policies SET condition = coalesce($2, condition), \
             description = coalesce($3, description), updated_at = now() \
             WHERE name = $1 RETURNING condition, description",
            &[&name, &body.condition, &body.description],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such policy."))?;
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "policy.changed", &name, row.get(0)).await?;
    Ok(Json(json!({
        "name": name,
        "condition": row.get::<_, Value>(0),
        "description": row.get::<_, String>(1),
        "used_by": tables_and_places_using(&app, &places_elsewhere(&app).await?, &name),
    })))
}

/// `DELETE /policies/{name}`: deletes a policy nothing uses.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
) -> Result<StatusCode> {
    let mut uses = tables_and_places_using(&app, &places_elsewhere(&app).await?, &name);
    uses.extend(
        app.catalog()
            .policies
            .iter()
            .filter(|(other, c)| **other != name && c.policies().contains(&name.as_str()))
            .map(|(other, _)| format!("policy:{other}")),
    );
    if !uses.is_empty() {
        return Err(
            Error::conflict(format!("It is used by {}.", uses.join(", ")))
                .code("in_use")
                .details(json!({"used_by": uses})),
        );
    }
    if app
        .db()
        .await?
        .execute("DELETE FROM pb.policies WHERE name = $1", &[&name])
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such policy."));
    }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "policy.deleted", &name, json!({})).await?;
    Ok(StatusCode::NO_CONTENT)
}
