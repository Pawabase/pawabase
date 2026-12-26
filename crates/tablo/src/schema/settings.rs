//! A table's settings, and what the database does because of them: the trigger that tells
//! changes, the index for search, and the one for "my own rows".

use kernel::{
    App, Caller, Credential, Ctx, Error, Result,
    caller::policy_context,
    catalog::{Rule, Table, TableSettings},
    crypto::sha256,
    policy::{Cond, ident},
};
use serde_json::{Value, json};

use crate::query::search::search_vector;

/// Reads settings as they were sent.
pub(crate) fn read_settings(value: Value) -> Result<TableSettings> {
    serde_json::from_value(value)
        .map_err(|e| Error::invalid(format!("The settings cannot be read: {e}.")))
}

/// Refuses settings that name what is not there.
fn check_settings(app: &App, table: &Table, s: &TableSettings) -> Result<()> {
    let policies = &app.catalog().policies;
    for f in s
        .owner_field
        .iter()
        .chain(&s.search)
        .chain(&s.hidden)
        .chain(&s.readonly)
    {
        if table.column(f).is_none() {
            return Err(
                Error::invalid(format!("{} has no field called \"{f}\".", table.name))
                    .code("unknown_field"),
            );
        }
    }
    for f in &s.search {
        if table
            .column(f)
            .is_some_and(|c| c.ty != "text" && !c.ty.starts_with("character varying"))
        {
            return Err(Error::invalid(format!(
                "\"{f}\" is not text, so it cannot be searched in."
            )));
        }
    }
    for (operation, rule) in &s.operations {
        let Rule::Policy(p) = rule else { continue };
        let cond = Cond::read(p)?;
        for f in cond.fields(policies)? {
            if table.column(&f).is_none() {
                return Err(Error::invalid(format!(
                    "The policy for {} looks at \"{f}\", which {} does not have.",
                    json!(operation).as_str().unwrap_or_default(),
                    table.name
                ))
                .code("unknown_field"));
            }
        }
        // what cannot become SQL for this table is told now, not when it is first asked
        let nobody = Ctx::default().policy_context();
        let someone = policy_context(
            Some(&Caller {
                id: kernel::id(),
                ..Default::default()
            }),
            &Credential::None,
            json!({}),
            &json!({}),
        );
        for ctx in [nobody, someone] {
            cond.to_sql(&ctx, policies, table, "t", &mut Default::default())?;
        }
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
        let client = app.db().await?;
        client
            .batch_execute(&format!(
                "DROP TRIGGER IF EXISTS pb_events ON public.{}",
                ident(&table.name)
            ))
            .await?;
        client
            .execute("DELETE FROM pb.tables WHERE name = $1", &[&table.name])
            .await?;
        return Ok(());
    };
    check_settings(app, table, &s)?;
    let name = ident(&table.name);
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    if s.events != table.settings.events || !table.exposed {
        tx.batch_execute(&format!(
            "DROP TRIGGER IF EXISTS pb_events ON public.{name}"
        ))
        .await?;
        if s.events {
            tx.batch_execute(&format!(
                "CREATE TRIGGER pb_events AFTER INSERT OR UPDATE OR DELETE ON \
                 public.{name} FOR EACH ROW EXECUTE FUNCTION pb.capture()"
            ))
            .await?;
        }
    }
    if s.search != table.settings.search {
        let mut new = table.clone();
        new.settings = s.clone();
        let index = search_index(&table.name);
        tx.batch_execute(&format!("DROP INDEX IF EXISTS public.{index}"))
            .await?;
        if let Some(looked_in) = search_vector(&new, "") {
            tx.batch_execute(&format!(
                "CREATE INDEX {index} ON public.{name} USING gin (({looked_in}))"
            ))
            .await?;
        }
    }
    // "my own rows" is asked all the time: without an index each time reads the whole table
    if let Some(owner) = s
        .owner_field
        .as_ref()
        .filter(|_| s.owner_field != table.settings.owner_field)
    {
        let has: bool = tx
            .query_one(
                "SELECT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON \
                 a.attrelid = i.indrelid AND a.attnum = i.indkey[0] WHERE \
                 i.indrelid = ('public.' || quote_ident($1))::regclass AND \
                 i.indpred IS NULL AND a.attname = $2::text)",
                &[&table.name, owner],
            )
            .await?
            .get(0);
        if !has {
            tx.batch_execute(&format!("CREATE INDEX ON public.{name} ({})", ident(owner)))
                .await?;
        }
    }
    tx.execute(
        "INSERT INTO pb.tables (name, settings) VALUES ($1, $2) ON \
         CONFLICT (name) DO UPDATE SET settings = excluded.settings, \
         updated_at = now()",
        &[
            &table.name,
            &serde_json::to_value(&s).map_err(Error::internal)?,
        ],
    )
    .await?;
    tx.commit().await?;
    Ok(())
}

/// The name of a table's search index. A hash, because a table's name may be as long as a name
/// can be.
pub(crate) fn search_index(table: &str) -> String {
    ident(&format!("pb_search_{}", &sha256(table)[..16]))
}
