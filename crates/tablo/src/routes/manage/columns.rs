//! `/rest/v1/manage/tables/{table}/columns`: the fields of a table.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use kernel::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    catalog::Table,
    policy::ident,
};
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};

use crate::schema::{
    alter::alter_table,
    columns::{
        NewColumn, References, column_sql, comment_sql, constraints_on, link_index, references_sql,
    },
    names::{check_name, find_table},
    rename::{field_moved, settings_without},
    types::{default_sql, type_of},
};

/// The table as the catalog has it now.
fn current_table(app: &App, table: &str) -> Result<Table> {
    Ok(find_table(&app.catalog(), table)?.clone())
}

/// What follows every change: the catalog is read again, and the audit log says who did it.
async fn record_change(
    app: &App,
    ctx: &Admin,
    action: &str,
    target: String,
    details: Value,
) -> Result<()> {
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, ctx, action, &target, details).await
}

/// `POST /tables/{table}/columns`: adds a field.
pub async fn add(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(table): Path<String>,
    Json(body): Json<NewColumn>,
) -> Result<(StatusCode, Json<Table>)> {
    let before = current_table(&app, &table)?;
    if body.primary {
        return Err(Error::invalid(
            "A table has one primary key, chosen when it is made.",
        ));
    }
    let mut all = vec![format!(
        "ALTER TABLE public.{} ADD COLUMN {}",
        ident(&table),
        column_sql(&app.catalog(), &body, None)?
    )];
    all.extend(link_index(&table, &body));
    if let Some(comment) = &body.comment {
        all.push(comment_sql(&table, &body.name, comment));
    }
    alter_table(&app, Some(&before), &all).await?;
    record_change(
        &app,
        &ctx,
        "column.created",
        format!("{table}.{}", body.name),
        json!({"type": body.ty}),
    )
    .await?;
    Ok((StatusCode::CREATED, Json(current_table(&app, &table)?)))
}

/// What to change about a field. `rename` and `name` mean the same.
#[derive(Deserialize)]
pub struct ColumnChange {
    rename: Option<String>,
    name: Option<String>,
    #[serde(rename = "type")]
    ty: Option<String>,
    nullable: Option<bool>,
    #[serde(default, deserialize_with = "present")]
    default: Option<Value>,
    unique: Option<bool>,
    #[serde(default, deserialize_with = "present")]
    references: Option<Value>,
    comment: Option<String>,
}

/// `null` that was written is not the same as nothing written.
fn present<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Option<Value>, D::Error> {
    Value::deserialize(d).map(Some)
}

/// `PATCH /tables/{table}/columns/{column}`: changes a field.
///
/// The statements are gathered first and run together, so a field is changed as asked or not at
/// all.
pub async fn change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path((table, column)): Path<(String, String)>,
    Json(body): Json<ColumnChange>,
) -> Result<Json<Table>> {
    let before = current_table(&app, &table)?;
    let was = before
        .column(&column)
        .ok_or_else(|| Error::not_found(format!("{table} has no field called \"{column}\".")))?
        .clone();
    let (t, c) = (
        format!("ALTER TABLE public.{}", ident(&table)),
        ident(&column),
    );
    let mut all = Vec::new();
    let mut ty = was.ty.clone();
    if let Some(new) = &body.ty {
        let new = type_of(new)?;
        if new != was.ty {
            if was.default.is_some() {
                all.push(format!("{t} ALTER COLUMN {c} DROP DEFAULT"));
            }
            all.push(format!(
                "{t} ALTER COLUMN {c} TYPE {new} USING {c}::text::{new}"
            ));
            if body.default.is_none()
                && let Some(old) = &was.default
            {
                all.push(format!(
                    "{t} ALTER COLUMN {c} SET DEFAULT {}",
                    default_sql(&new, &json!(old))?
                ));
            }
            ty = new;
        }
    }
    if let Some(value) = &body.default {
        all.push(if value.is_null() || value == "" {
            format!("{t} ALTER COLUMN {c} DROP DEFAULT")
        } else {
            format!(
                "{t} ALTER COLUMN {c} SET DEFAULT {}",
                default_sql(&ty, value)?
            )
        });
    }
    if let Some(nullable) = body.nullable.filter(|n| *n != was.nullable) {
        all.push(format!(
            "{t} ALTER COLUMN {c} {} NOT NULL",
            if nullable { "DROP" } else { "SET" }
        ));
    }
    if let Some(unique) = body.unique.filter(|u| *u != was.unique) {
        if unique {
            all.push(format!("{t} ADD UNIQUE ({c})"));
        } else {
            if before.primary_key.as_ref() == Some(&column) {
                return Err(Error::invalid("The primary key is always unique."));
            }
            for name in constraints_on(&app, &table, &column, "u").await? {
                all.push(format!("{t} DROP CONSTRAINT {}", ident(&name)));
            }
        }
    }
    if let Some(to) = &body.references {
        for name in constraints_on(&app, &table, &column, "f").await? {
            all.push(format!("{t} DROP CONSTRAINT {}", ident(&name)));
        }
        if !to.is_null() {
            let to: References =
                serde_json::from_value(to.clone()).map_err(|e| Error::invalid(e.to_string()))?;
            all.push(format!(
                "{t} ADD FOREIGN KEY ({c}){}",
                references_sql(&app.catalog(), &to, None)?
            ));
        }
    }
    if let Some(comment) = &body.comment {
        all.push(comment_sql(&table, &column, comment));
    }
    let new = body.rename.or(body.name).filter(|n| *n != column);
    if let Some(new) = &new {
        all.push(format!(
            "{t} RENAME COLUMN {c} TO {}",
            ident(check_name(new)?)
        ));
    }
    let settings = new
        .as_deref()
        .map(|new| settings_without(&app, &before, &column, Some(new)))
        .transpose()?;
    alter_table(&app, Some(&before), &all).await?;
    if let Some(settings) = settings {
        field_moved(&app, &before, settings).await?;
    }
    record_change(
        &app,
        &ctx,
        "column.changed",
        format!("{table}.{column}"),
        json!({"rename": new, "type": ty}),
    )
    .await?;
    Ok(Json(current_table(&app, &table)?))
}

/// `DELETE /tables/{table}/columns/{column}`: removes a field, unless a policy looks at it.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path((table, column)): Path<(String, String)>,
) -> Result<StatusCode> {
    let before = current_table(&app, &table)?;
    if before.column(&column).is_none() {
        return Err(Error::not_found(format!(
            "{table} has no field called \"{column}\"."
        )));
    }
    if before.primary_key.as_ref() == Some(&column) {
        return Err(Error::conflict("The primary key cannot be removed."));
    }
    let settings = settings_without(&app, &before, &column, None)?;
    alter_table(
        &app,
        Some(&before),
        &[format!(
            "ALTER TABLE public.{} DROP COLUMN {}",
            ident(&table),
            ident(&column)
        )],
    )
    .await?;
    field_moved(&app, &before, settings).await?;
    record_change(
        &app,
        &ctx,
        "column.deleted",
        format!("{table}.{column}"),
        json!({}),
    )
    .await?;
    Ok(StatusCode::NO_CONTENT)
}
