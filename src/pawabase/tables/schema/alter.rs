//! Changes to a table's shape, all or none.

use crate::engine::{App, Error, Result, catalog::Table, db::SQL_ROLE, policy::ident};
use ax1s_db::{Refused, Sql};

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
    let tx = app.sql.begin().await?;
    tx.script("SET LOCAL lock_timeout = '5s'").await?;
    for statement in statements {
        tx.script(statement).await.map_err(|e| {
            if e.downcast_ref::<Refused>().is_some_and(|said| said.code == "55P03") {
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
    let db = &app.db;
    let owner: String = db
        .value(Sql::numbered(
            "SELECT pg_get_userbyid(relowner)::text FROM pg_class WHERE oid \
             = to_regclass($1)",
            &[&format!("public.{}", ident(&table.name))],
        ))
        .await?;
    if owner != SQL_ROLE {
        db.script(&format!("ALTER TABLE public.{} OWNER TO {}", ident(&table.name), SQL_ROLE))
            .await?;
    }
    Ok(())
}
