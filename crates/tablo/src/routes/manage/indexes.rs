//! `/rest/v1/manage/tables/{table}/indexes`: the indexes of a table.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use kernel::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    policy::ident,
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::schema::{
    alter::{alter_table, take_ownership},
    names::find_table,
};

/// The indexes of a table, with their fields in order, their size, and how often they were used.
const INDEXES: &str = "SELECT i.relname::text, x.indisunique, x.indisprimary, \
    pg_relation_size(i.oid)::bigint, am.amname::text, s.idx_scan,
  ARRAY(SELECT coalesce((SELECT a.attname::text FROM \
    pg_attribute a WHERE a.attrelid = x.indrelid AND a.attnum = \
    k.n), '(' || pg_get_indexdef(x.indexrelid, k.at::int, true) || \
    ')') FROM unnest(x.indkey::int2[]) WITH ORDINALITY k(n, at) \
    ORDER BY k.at)
FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN \
    pg_am am ON am.oid = i.relam LEFT JOIN pg_stat_user_indexes s ON \
    s.indexrelid = x.indexrelid WHERE x.indrelid = to_regclass($1) \
    ORDER BY 1";

/// `GET …/indexes`: the indexes of a table.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(table): Path<String>,
) -> Result<Json<Value>> {
    find_table(&app.catalog(), &table)?;
    let rows = app
        .db()
        .await?
        .query(INDEXES, &[&format!("public.{}", ident(&table))])
        .await?;
    Ok(Json(json!({
        "data": rows.iter().map(|r| json!({
            "name": r.get::<_, String>(0),
            "unique": r.get::<_, bool>(1),
            "primary": r.get::<_, bool>(2),
            "bytes": r.get::<_, i64>(3),
            "kind": r.get::<_, String>(4),
            "used": r.get::<_, Option<i64>>(5),
            "columns": r.get::<_, Vec<String>>(6),
        })).collect::<Vec<_>>(),
    })))
}

/// An index to make. Without a `kind`, one that fits the field is chosen.
#[derive(Deserialize)]
pub struct NewIndex {
    columns: Vec<String>,
    #[serde(default)]
    unique: bool,
    #[serde(default)]
    kind: Option<String>,
    #[serde(default)]
    metric: Option<String>,
}

/// `POST …/indexes`: makes an index while the table goes on being used.
pub async fn add(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(table): Path<String>,
    Json(body): Json<NewIndex>,
) -> Result<(StatusCode, Json<Value>)> {
    let before = find_table(&app.catalog(), &table)?.clone();
    if body.columns.is_empty() || body.columns.len() > 8 {
        return Err(Error::invalid("An index is on 1 to 8 fields."));
    }
    let mut fields = Vec::new();
    for name in &body.columns {
        fields.push(before.column(name).ok_or_else(|| {
            Error::invalid(format!("{table} has no field called \"{name}\".")).code("unknown_field")
        })?);
    }
    let vector = fields[0].ty.starts_with("vector");
    let kind = body.kind.as_deref().unwrap_or(if vector {
        "hnsw"
    } else if fields.len() == 1 && (fields[0].ty == "jsonb" || fields[0].ty.ends_with("[]")) {
        "gin"
    } else {
        "btree"
    });
    let list = fields
        .iter()
        .map(|c| ident(&c.name))
        .collect::<Vec<_>>()
        .join(", ");
    let on = match kind {
        "btree" | "gin" => format!("{kind} ({list})"),
        "hnsw" if vector && fields.len() == 1 => format!(
            "hnsw ({list} {})",
            match body.metric.as_deref().unwrap_or("cosine") {
                "cosine" => "vector_cosine_ops",
                "l2" => "vector_l2_ops",
                "ip" => "vector_ip_ops",
                _ => return Err(Error::invalid("The metric is cosine, l2 or ip.")),
            }
        ),
        _ => {
            return Err(Error::invalid(
                "An index is btree, gin, or hnsw for one vector field.",
            ));
        }
    };
    take_ownership(&app, &before).await?;
    // built beside the table's work, not in its way; that cannot be in a transaction
    let client = app.sql.get().await?;
    let name = format!(
        "{}_{}_idx",
        &table[..table.len().min(30)],
        &kernel::id().to_lowercase()[16..]
    );
    client
        .batch_execute("SET statement_timeout = '10min'")
        .await?;
    if let Err(error) = client
        .batch_execute(&format!(
            "CREATE {}INDEX CONCURRENTLY {} ON public.{} USING {on}",
            if body.unique { "UNIQUE " } else { "" },
            ident(&name),
            ident(&table)
        ))
        .await
    {
        let _ = client
            .batch_execute(&format!("DROP INDEX IF EXISTS public.{}", ident(&name)))
            .await; // one half built is left behind otherwise
        return Err(error.into());
    }
    audit(
        &app.db().await?,
        &ctx,
        "index.created",
        &format!("{table}.{name}"),
        json!({"columns": body.columns, "unique": body.unique}),
    )
    .await?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"name": name, "columns": body.columns, "unique": body.unique, "kind": kind})),
    ))
}

/// `DELETE …/indexes/{index}`: removes an index. One that belongs to a constraint goes with it.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path((table, index)): Path<(String, String)>,
) -> Result<StatusCode> {
    let before = find_table(&app.catalog(), &table)?.clone();
    let row = app
        .db()
        .await?
        .query_opt(
            "SELECT (SELECT conname::text FROM pg_constraint k WHERE \
             k.conindid = x.indexrelid AND k.contype IN ('p', 'u', 'x')), \
             x.indisprimary FROM pg_index x JOIN pg_class i ON i.oid = \
             x.indexrelid WHERE x.indrelid = to_regclass($1) AND \
             i.relname::text = $2",
            &[&format!("public.{}", ident(&table)), &index],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such index."))?;
    if row.get(1) {
        return Err(Error::conflict(
            "The primary key's index cannot be removed.",
        ));
    }
    alter_table(
        &app,
        Some(&before),
        &[match row.get::<_, Option<String>>(0) {
            Some(c) => format!(
                "ALTER TABLE public.{} DROP CONSTRAINT {}",
                ident(&table),
                ident(&c)
            ),
            None => format!("DROP INDEX public.{}", ident(&index)),
        }],
    )
    .await?;
    app.changed(Changed::Catalog).await?;
    audit(
        &app.db().await?,
        &ctx,
        "index.deleted",
        &format!("{table}.{index}"),
        json!({}),
    )
    .await?;
    Ok(StatusCode::NO_CONTENT)
}
