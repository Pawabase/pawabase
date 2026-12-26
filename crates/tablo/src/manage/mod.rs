//! What Studio and code with a secret key change about the data itself.

mod columns;
mod indexes;
mod policies;
mod sql;
mod tables;

use std::sync::Arc;
use axum::{Router, routing::{delete, get, patch, post}};
use kernel::{App, Error, Result, catalog::Table};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/tables", get(tables::list).post(tables::create))
        .route("/tables/{table}", get(tables::one).patch(tables::change).delete(tables::remove))
        .route("/tables/{table}/columns", post(columns::add))
        .route("/tables/{table}/columns/{column}", patch(columns::change).delete(columns::remove))
        .route("/tables/{table}/indexes", get(indexes::list).post(indexes::add))
        .route("/tables/{table}/indexes/{index}", delete(indexes::remove))
        .route("/policies", get(policies::list).post(policies::create))
        .route("/policies/try", post(policies::attempt))
        .route("/policies/{name}", patch(policies::change).delete(policies::remove))
        .route("/sql", post(sql::run))
        .route("/sql/saved", get(sql::saved).post(sql::save))
        .route("/sql/saved/{id}", delete(sql::forget))
        .route("/openapi", get(crate::docs::openapi))
        .route("/types", get(crate::docs::types))
}
/// A name for a table, field or index.
fn name(text: &str) -> Result<&str> {
    let fits = text.len() <= 63 && text.starts_with(|c: char| c.is_ascii_lowercase() || c == '_') && text.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    if fits { Ok(text) } else { Err(Error::invalid(format!("\"{text}\" cannot be a name: use small letters, digits and _, and start with a letter."))) }
}
fn found<'a>(app: &'a kernel::catalog::Catalog, table: &str) -> Result<&'a Table> { app.tables.get(table).ok_or_else(|| Error::not_found(format!("There is no table called \"{table}\"."))) }
/// Changes to a table's shape, all or none, done by the role that owns the project's tables: nothing here can reach ours.
async fn alter(app: &App, table: Option<&Table>, statements: &[String]) -> Result<()> {
    if let Some(table) = table { own(app, table).await?; }
    let mut client = app.sql.get().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    for statement in statements {
        tx.batch_execute(statement).await.map_err(|e| if e.code().is_some_and(|c| c.code() == "55P03") { Error::conflict("The table is busy. Try again in a moment.").code("try_again") } else { e.into() })?;
    }
    tx.commit().await?;
    Ok(())
}
/// A table made outside Studio belongs to whoever made it; to change it here it becomes the project's.
async fn own(app: &App, table: &Table) -> Result<()> {
    let client = app.db().await?;
    let owner: String = client.query_one("SELECT pg_get_userbyid(relowner)::text FROM pg_class WHERE oid = to_regclass($1)", &[&format!("public.{}", kernel::policy::ident(&table.name))]).await?.get(0);
    if owner != kernel::db::SQL_ROLE { client.batch_execute(&format!("ALTER TABLE public.{} OWNER TO {}", kernel::policy::ident(&table.name), kernel::db::SQL_ROLE)).await?; }
    Ok(())
}
