//! Changes to a table's shape, all or none.

use crate::engine::{App, Error, Result, catalog::Table, db::SQL_ROLE, policy::ident};

/// Changes to a table's shape, all or none, done by the role that owns the project's tables:
/// nothing here can reach ours.
pub(crate) async fn alter_table(
    app: &App,
    table: Option<&Table>,
    statements: &[String],
) -> Result<()> {
    if let Some(table) = table {
        take_ownership(app, table).await?;
    }
    let mut client = app.sql.get().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    for statement in statements {
        tx.batch_execute(statement).await.map_err(|e| {
            if e.code().is_some_and(|c| c.code() == "55P03") {
                Error::conflict("The table is busy. Try again in a moment.").code("try_again")
            } else {
                e.into()
            }
        })?;
    }
    tx.commit().await?;
    Ok(())
}

/// A table made outside Studio belongs to whoever made it; to change it here it becomes the
/// project's.
pub(crate) async fn take_ownership(app: &App, table: &Table) -> Result<()> {
    let client = app.db().await?;
    let owner: String = client
        .query_one(
            "SELECT pg_get_userbyid(relowner)::text FROM pg_class WHERE oid \
             = to_regclass($1)",
            &[&format!("public.{}", ident(&table.name))],
        )
        .await?
        .get(0);
    if owner != SQL_ROLE {
        client
            .batch_execute(&format!(
                "ALTER TABLE public.{} OWNER TO {}",
                ident(&table.name),
                SQL_ROLE
            ))
            .await?;
    }
    Ok(())
}
