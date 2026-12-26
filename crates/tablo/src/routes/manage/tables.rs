//! `/rest/v1/manage/tables`: making, changing and removing tables.
//!
//! After every change the catalog is read again, here and on every other server, before the
//! answer is given: the next request already knows the new shape.

use std::{collections::HashMap, sync::Arc};

use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
};
use kernel::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    catalog::{Table, TableSettings},
    policy::ident,
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::schema::{
    alter::alter_table,
    columns::{self, NewColumn},
    names::{check_name, find_table},
    settings::{read_settings, search_index, store_settings},
};

/// `GET /tables`: the tables by their name, also those that are not in the API.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(query): Query<HashMap<String, String>>,
) -> Json<Value> {
    let catalog = app.catalog();
    let q = query.get("q").map(|q| q.to_lowercase());
    let mut all: Vec<&Table> = catalog
        .tables
        .values()
        .filter(|t| q.as_ref().is_none_or(|q| t.name.contains(q.as_str())))
        .filter(|t| {
            query
                .get("exposed")
                .is_none_or(|e| (e == "true") == t.exposed)
        })
        .collect();
    all.sort_by(|a, b| a.name.cmp(&b.name));
    let number = |name: &str, or: usize| {
        query
            .get(name)
            .and_then(|v| v.parse::<usize>().ok())
            .unwrap_or(or)
            .max(1)
    };
    let (page, per_page) = (number("page", 1), number("per_page", 200).min(200));
    let shown: Vec<&&Table> = all
        .iter()
        .skip((page - 1).saturating_mul(per_page))
        .take(per_page)
        .collect();
    Json(json!({"data": shown, "page": page, "per_page": per_page, "total": all.len()}))
}

/// `GET /tables/{table}`: one table with its fields and settings.
pub async fn one(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(table): Path<String>,
) -> Result<Json<Table>> {
    Ok(Json(find_table(&app.catalog(), &table)?.clone()))
}

/// A table to make.
#[derive(Deserialize)]
pub struct NewTable {
    name: String,
    #[serde(default)]
    columns: Vec<NewColumn>,
    #[serde(default)]
    settings: Option<Value>,
}

/// `POST /tables`: makes a table and puts it into the API.
///
/// Without a primary key it gets a field `id`. When the settings do not fit, the table is
/// removed again.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(mut body): Json<NewTable>,
) -> Result<(StatusCode, Json<Table>)> {
    let table = check_name(&body.name)?.to_owned();
    let catalog = app.catalog();
    if catalog.tables.contains_key(&table) {
        return Err(
            Error::conflict(format!("There is a table called \"{table}\" already."))
                .code("already_exists"),
        );
    }
    if table == "batch" || table == "manage" {
        return Err(Error::invalid(format!(
            "\"{table}\" is an address of ours. Choose another name."
        )));
    }
    if !body.columns.iter().any(|c| c.primary) {
        // a field called id is the key; without one, there is one
        match body.columns.iter_mut().find(|c| c.name == "id") {
            Some(id) => id.primary = true,
            None => body.columns.insert(
                0,
                serde_json::from_value(json!({"name": "id", "type": "uuid", "primary": true}))
                    .map_err(Error::internal)?,
            ),
        }
    }
    let mut parts = Vec::new();
    for c in &body.columns {
        parts.push(columns::column_sql(&catalog, c, Some(&table))?);
    }
    let mut all = vec![format!(
        "CREATE TABLE public.{} ({})",
        ident(&table),
        parts.join(", ")
    )];
    all.extend(
        body.columns
            .iter()
            .filter_map(|c| columns::link_index(&table, c)),
    );
    let given = body
        .settings
        .map(read_settings)
        .transpose()?
        .unwrap_or_default();
    alter_table(&app, None, &all).await?;
    app.changed(Changed::Catalog).await?;
    if let Err(error) = store_settings(&app, find_table(&app.catalog(), &table)?, Some(given)).await
    {
        // the settings do not fit the table: neither is made
        alter_table(
            &app,
            None,
            &[format!("DROP TABLE public.{}", ident(&table))],
        )
        .await?;
        app.changed(Changed::Catalog).await?;
        return Err(error);
    }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "table.created", &table, json!({})).await?;
    Ok((
        StatusCode::CREATED,
        Json(find_table(&app.catalog(), &table)?.clone()),
    ))
}

/// What to change about a table. Only what is sent changes.
#[derive(Deserialize)]
pub struct TableChange {
    rename: Option<String>,
    settings: Option<Value>,
    exposed: Option<bool>,
}

/// `PATCH /tables/{table}`: changes the settings, the name, or whether it is in the API.
pub async fn change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(table): Path<String>,
    Json(body): Json<TableChange>,
) -> Result<Json<Table>> {
    let before = find_table(&app.catalog(), &table)?.clone();
    if let Some(given) = &body.settings {
        // only what is sent changes
        let mut merged = serde_json::to_value(&before.settings).map_err(Error::internal)?;
        let given = given
            .as_object()
            .ok_or_else(|| Error::invalid("The settings are an object."))?;
        for (key, value) in given {
            merged[key] = value.clone();
        }
        store_settings(&app, &before, Some(read_settings(merged)?)).await?;
    } else if body.exposed == Some(true) && !before.exposed {
        store_settings(&app, &before, Some(TableSettings::default())).await?;
    }
    if body.exposed == Some(false) {
        store_settings(&app, &before, None).await?;
    }
    let mut now = table.clone();
    if let Some(new) = body.rename.filter(|n| *n != table) {
        if app.catalog().tables.contains_key(&new) {
            return Err(Error::conflict(format!(
                "There is a table called \"{new}\" already."
            )));
        }
        let mut all = vec![format!(
            "ALTER TABLE public.{} RENAME TO {}",
            ident(&table),
            ident(check_name(&new)?)
        )];
        if !before.settings.search.is_empty() {
            all.push(format!(
                "ALTER INDEX IF EXISTS public.{} RENAME TO {}",
                search_index(&table),
                search_index(&new)
            ));
        }
        alter_table(&app, Some(&before), &all).await?;
        app.db()
            .await?
            .execute(
                "UPDATE pb.tables SET name = $2, updated_at = now() WHERE name = $1",
                &[&table, &new],
            )
            .await?;
        now = new;
    }
    app.changed(Changed::Catalog).await?;
    audit(
        &app.db().await?,
        &ctx,
        "table.changed",
        &table,
        json!({"name": now, "settings": body.settings, "exposed": body.exposed}),
    )
    .await?;
    Ok(Json(find_table(&app.catalog(), &now)?.clone()))
}

/// `DELETE /tables/{table}`: removes a table and its rows, unless another table points at it.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(table): Path<String>,
) -> Result<StatusCode> {
    let before = find_table(&app.catalog(), &table)?.clone();
    if let Some(other) = app
        .catalog()
        .tables
        .values()
        .find(|t| t.name != table && t.links.iter().any(|l| l.table == table))
    {
        return Err(Error::conflict(format!(
            "{} points at this table. Remove that field first.",
            other.name
        ))
        .code("in_use"));
    }
    alter_table(
        &app,
        Some(&before),
        &[format!("DROP TABLE public.{}", ident(&table))],
    )
    .await?;
    app.db()
        .await?
        .execute("DELETE FROM pb.tables WHERE name = $1", &[&table])
        .await?;
    app.changed(Changed::Catalog).await?;
    audit(
        &app.db().await?,
        &ctx,
        "table.deleted",
        &table,
        json!({"rows": before.rows}),
    )
    .await?;
    Ok(StatusCode::NO_CONTENT)
}
