//! A table's settings, and what the database does because of them: the trigger that tells
//! changes, the index for search, and the one for "my own rows".

use crate::engine::{
    App, Error, Result,
    catalog::{Rule, Table, TableSettings, decidable},
    policy::{Cond, ident},
};
use ax1s_db::sql;
use serde_json::{Value, json};

use crate::tables::query::search::search_vector;

/// Reads settings as they were sent.
pub(crate) fn read_settings(value: Value) -> Result<TableSettings> {
    serde_json::from_value(value)
        .map_err(|e| Error::invalid(format!("The settings cannot be read: {e}.")))
}

/// Refuses settings that name what is not there.
fn check_settings(app: &App, table: &Table, s: &TableSettings) -> Result<()> {
    let policies = &app.catalog().policies;
    // one that is on the list already may be gone by now, and stays on it in case it comes back
    let old = |f: &&String| {
        let was = &table.settings;
        !was.hidden.contains(f) && !was.readonly.contains(f)
    };
    let kept = s.hidden.iter().chain(&s.readonly).filter(old);
    for f in s.owner_field.iter().chain(&s.search).chain(kept) {
        if table.column(f).is_none() {
            return Err(Error::invalid(format!("{} has no field called \"{f}\".", table.name))
                .code("unknown_field"));
        }
    }
    for f in &s.search {
        if table.column(f).is_some_and(|c| c.ty != "text" && !c.ty.starts_with("character varying"))
        {
            return Err(Error::invalid(format!(
                "\"{f}\" is not text, so it cannot be searched in."
            )));
        }
    }
    for (operation, rule) in &s.operations {
        let Rule::Policy(p) = rule else { continue };
        decidable(&Cond::read(p)?, policies, table).map_err(|error| {
            let operation = json!(operation);
            let operation = operation.as_str().unwrap_or_default();
            match error.0.strip_prefix("It ") {
                Some(what) => Error::invalid(format!("The policy for {operation} {what}"))
                    .code("unknown_field"),
                None => error.into(),
            }
        })?;
    }
    s.rules()?;
    Ok(())
}

/// Stores a table's settings and what the database does because of them. `None` takes it out of
/// the API.
pub(crate) async fn store_settings(
    app: &App,
    table: &Table,
    given: Option<TableSettings>,
) -> Result<()> {
    let Some(s) = given else {
        let db = &app.db;
        db.script(&format!("DROP TRIGGER IF EXISTS pb_events ON public.{}", ident(&table.name)))
            .await?;
        // remembered, or it would be taken in again as a table nobody told us about
        db.run(sql!(
            "UPDATE pb.tables SET settings = '{{}}', off = true, updated_at = now()
            WHERE oid = {table.oid}"
        ))
        .await?;
        return Ok(());
    };
    check_settings(app, table, &s)?;
    let name = ident(&table.name);
    let db = &app.db;
    let tx = db.begin().await?;
    tx.script("SET LOCAL lock_timeout = '5s'").await?;
    // somebody else may have changed the tables since they were read: what is said here is about
    // the one that was seen, not about another that has its name now
    let same: bool = tx
        .value(sql!(
            "SELECT to_regclass('public.' || quote_ident({table.name})) IS NOT DISTINCT FROM {table.oid}"
        ))
        .await?;
    if !same {
        return Err(
            Error::conflict("The table was changed just now. Look at it again.").code("try_again")
        );
    }
    if s.events != table.settings.events || !table.exposed {
        tx.script(&format!("DROP TRIGGER IF EXISTS pb_events ON public.{name}")).await?;
        if s.events {
            tx.script(&format!(
                "CREATE TRIGGER pb_events AFTER INSERT OR UPDATE OR DELETE ON \
                 public.{name} FOR EACH ROW EXECUTE FUNCTION pb.capture()"
            ))
            .await?;
        }
    }
    if s.search != table.settings.search {
        let mut new = table.clone();
        new.settings = s.clone();
        let old: Vec<String> = tx
            .values(sql!(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                WHERE i.indrelid = {table.oid} AND c.relname LIKE 'pb\\_search\\_%'"
            ))
            .await?;
        for index in old {
            tx.script(&format!("DROP INDEX public.{}", ident(&index))).await?;
        }
        // never the name of another table's, whatever the two are called later
        let index = ident(&format!("pb_search_{}", crate::engine::id().to_lowercase()));
        if let Some(looked_in) = search_vector(&new, "") {
            tx.script(&format!("CREATE INDEX {index} ON public.{name} USING gin (({looked_in}))"))
                .await?;
        }
    }
    // "my own rows" is asked all the time: without an index each time reads the whole table
    if let Some(owner) =
        s.owner_field.as_ref().filter(|_| s.owner_field != table.settings.owner_field)
    {
        let has: bool = tx
            .value(sql!(
                "SELECT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON \
                 a.attrelid = i.indrelid AND a.attnum = i.indkey[0] WHERE \
                 i.indrelid = ('public.' || quote_ident({table.name}))::regclass AND \
                 i.indpred IS NULL AND a.attname = {owner}::text)"
            ))
            .await?;
        if !has {
            tx.script(&format!("CREATE INDEX ON public.{name} ({})", ident(owner))).await?;
        }
    }
    let settings = serde_json::to_value(&s).map_err(Error::internal)?;
    let stored = tx
        .run(sql!(
            "UPDATE pb.tables SET settings = {settings}, off = false, updated_at = now()
            WHERE oid = {table.oid}"
        ))
        .await?;
    if stored == 0 {
        tx.run(sql!(
            "INSERT INTO pb.tables (name, oid, columns, settings)
            SELECT name, oid, columns, {settings} FROM pb.present WHERE oid = {table.oid}"
        ))
        .await?;
    }
    tx.commit().await?;
    Ok(())
}
