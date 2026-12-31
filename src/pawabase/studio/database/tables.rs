//! Schemas, tables and their columns, as Postgres has them.

use crate::engine::policy::ident;
use crate::engine::{Error, Result};
use ax1s_db::{Sql, sql};
use serde_json::{Value, json};

use crate::studio::client::Studio;
use crate::studio::request::{Asked, asked, encode};
use crate::studio::tables::indexes_of;
use crate::studio::tables::shape::check_name;

/// Our own schemas: shown, never changed from here.
const OURS: &str = "('pb', 'auth', 'files', 'fn', 'control', 'realtime', \
             'tablo', 'studio', 'parked')";
/// The schema a page asked for; `public` when it did not say. Postgres's own are not given out.
pub fn schema_of(query: &Asked) -> Result<&str> {
    let schema = asked(query, "schema").unwrap_or("public");
    check_name(schema)?;
    if schema.starts_with("pg_") || schema == "information_schema" {
        return Err(Error::not_found("There is no such schema."));
    }
    Ok(schema)
}

/// A table's columns in their order. A table without any is one that is not there.
pub async fn columns(studio: &Studio, schema: &str, table: &str) -> Result<Vec<Value>> {
    let all = studio
        .rows(
            "SELECT jsonb_build_object('name', a.attname, 'type', \
             format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull, 'default', \
             pg_get_expr(d.adbin, d.adrelid), 'primary_key', EXISTS (SELECT 1 FROM pg_index i \
             WHERE i.indrelid = a.attrelid AND i.indisprimary AND a.attnum = ANY \
             (i.indkey::int2[])))
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum \
             = a.attnum WHERE a.attrelid = to_regclass($1) AND a.attnum > 0 AND NOT \
             a.attisdropped ORDER BY a.attnum",
            &[&format!("{}.{}", ident(schema), ident(table))],
        )
        .await?;
    if all.is_empty() {
        Err(Error::not_found(format!("There is no table called \"{table}\".")))
    } else {
        Ok(all)
    }
}

/// One table: its columns, its indexes, what it points at, and how many rows it has.
pub async fn table(studio: &Studio, schema: &str, table: &str) -> Result<Value> {
    let (full, columns) =
        (format!("{}.{}", ident(schema), ident(table)), columns(studio, schema, table).await?);
    let mut indexes = indexes_of(studio, &full).await?;
    for i in &mut indexes {
        i["name"] = i["physical"].clone();
        i["partial"] = json!(!i["predicate"].is_null());
        i["auto"] = json!(i["primary"] == true || i["constraint"] == true);
    }
    let keys = studio
        .rows(
            "SELECT jsonb_build_object('column', a.attname, \
             'references', jsonb_build_object('table', f.relname, 'column', b.attname), \
             'table', f.relname, 'to', b.attname) FROM pg_constraint k JOIN pg_class f ON \
             f.oid = k.confrelid
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1] JOIN \
             pg_attribute b ON b.attrelid = f.oid AND b.attnum = k.confkey[1] WHERE k.conrelid \
             = to_regclass($1) AND k.contype = 'f'",
            &[&full],
        )
        .await?;
    // counted when that is quick, estimated when it is not
    let db = studio.db();
    let about: i64 = db
        .value(sql!("SELECT reltuples::bigint FROM pg_class WHERE oid = to_regclass({full})"))
        .await?;
    let rows: i64 = if about < 200_000 {
        db.value(Sql::raw(format!("SELECT count(*) FROM {full}"))).await?
    } else {
        about
    };
    Ok(json!({
        "name": table,
        "schema": if schema == "public" { Value::Null } else { json!(schema) },
        "columns": columns,
        "indexes": indexes,
        "foreign_keys": keys,
        "rows": rows,
        "locked": OURS.contains(&format!("'{schema}'"))
    }))
}

/// Every schema and every table there is, the project's own first.
pub async fn overview(studio: &Studio, query: &Asked) -> Result<Value> {
    // read from Postgres here: what the other pages are told is to be the same
    studio.app.notice().await?;
    let schemas = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('name', nspname, 'locked', \
             nspname IN {OURS}) FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> \
             'information_schema' ORDER BY nspname <> 'public', nspname"
            ),
            &[],
        )
        .await?;
    let mut tables = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('name', c.relname, 'schema', \
             n.nspname, 'locked', n.nspname IN {OURS}, 'resource', CASE WHEN n.nspname = \
             'public' THEN (SELECT c.relname FROM pb.tables t WHERE t.oid = c.oid AND NOT t.off) END)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN \
             ('r', 'p', 'v', 'm') AND n.nspname !~ '^pg_' AND n.nspname <> \
             'information_schema' ORDER BY n.nspname <> 'public', n.nspname, c.relname"
            ),
            &[],
        )
        .await?;
    let catalog = studio.app.catalog();
    for shown in tables.iter_mut().filter(|t| t["resource"].is_string()) {
        let Some(table) = shown["resource"].as_str().and_then(|n| catalog.tables.get(n)) else {
            continue;
        };
        // nobody has said yet who may use it; and rules that let nobody in until they are changed
        let (unanswered, broken) =
            (table.settings.operations.is_empty(), !table.problems.is_empty());
        shown["unanswered"] = json!(unanswered);
        shown["broken"] = json!(broken);
    }
    Ok(json!({
        "dialect": "postgres",
        "schema": schema_of(query)?,
        "schemas": schemas,
        "tables": tables
    }))
}

/// Drops a table of the project, through the data API, which refuses when others point at it.
pub async fn remove(studio: &Studio, name: &str, query: &Asked) -> Result<Value> {
    if schema_of(query)? != "public" {
        return Err(Error::forbidden("That table is Pawabase's own."));
    }
    studio.ask("DELETE", &format!("/rest/v1/manage/tables/{}", encode(name)), None).await?;
    Ok(json!({"dropped": name}))
}
