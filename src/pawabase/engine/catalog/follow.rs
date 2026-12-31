//! Keeping `pb.tables` with the tables it is about, however those were changed: in Studio, with
//! SQL, or by another program.
//!
//! What is set about a table is tied to Postgres's own number for it. So it goes along when the
//! table is renamed, and is gone when the table is: another that takes the name later begins
//! with nothing, which lets nobody in without a secret key.

use std::collections::BTreeSet;

use ax1s_db::{Db, Executor, Record, Sql, sql};
use serde_json::Value;

use super::{
    Rule, TableSettings,
    rename::{Renames, rename_in_policy},
};
use crate::engine::{
    Error, Result,
    policy::{Cond, Policies},
};

/// In this order: what is gone makes place for a new name, and two tables may change names with
/// each other. The first line lets one server at a time through.
const FOLLOW: &str = "
SELECT pg_advisory_xact_lock(7241002);

-- restored somewhere else, tables have other numbers: there the names are what is known
WITH moved AS (
    INSERT INTO pb.settings (name, value) VALUES ('place', to_jsonb(pb.place()))
    ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = now()
        WHERE pb.settings.value IS DISTINCT FROM excluded.value
    RETURNING 1
)
UPDATE pb.tables SET oid = NULL, columns = NULL WHERE EXISTS (SELECT 1 FROM moved);

UPDATE pb.tables t SET oid = p.oid, columns = p.columns FROM pb.present p
WHERE t.oid IS NULL AND p.name = t.name
    AND NOT EXISTS (SELECT 1 FROM pb.tables other WHERE other.oid = p.oid);

DELETE FROM pb.tables t WHERE NOT EXISTS (SELECT 1 FROM pb.present p WHERE p.oid = t.oid);

UPDATE pb.tables t SET name = ' ' || t.oid FROM pb.present p
WHERE p.oid = t.oid AND p.name <> t.name;
UPDATE pb.tables t SET name = p.name, updated_at = now() FROM pb.present p
WHERE p.oid = t.oid AND p.name <> t.name;

-- a table nobody told us about is served to secret keys, until somebody says who else
INSERT INTO pb.tables (name, oid, columns)
SELECT p.name, p.oid, p.columns FROM pb.present p
WHERE NOT p.of_extension AND NOT EXISTS (SELECT 1 FROM pb.tables t WHERE t.oid = p.oid)
ON CONFLICT DO NOTHING;";

/// Something short that is different after any table changed its shape.
///
/// Each row of Postgres's own lists carries the transaction that wrote it. Counting rows, as
/// `ANALYZE` does, writes none.
const MARK: &str = "
WITH t AS (
    SELECT oid, xmin FROM pg_class
    WHERE relnamespace = to_regnamespace('public') AND relkind IN ('r', 'p')
)
SELECT concat_ws(
    ':',
    (SELECT concat(count(*), '.', sum(hashtext(concat(oid, ' ', xmin))::bigint)) FROM t),
    (SELECT concat(count(*), '.', sum(hashtext(concat(attrelid, ' ', attnum, ' ', a.xmin))::bigint))
        FROM pg_attribute a JOIN t ON t.oid = a.attrelid WHERE a.attnum > 0),
    (SELECT concat(count(*), '.', sum(hashtext(concat(d.oid, ' ', d.xmin))::bigint))
        FROM pg_attrdef d JOIN t ON t.oid = d.adrelid),
    (SELECT concat(count(*), '.', sum(hashtext(concat(indexrelid, ' ', i.xmin))::bigint))
        FROM pg_index i JOIN t ON t.oid = i.indrelid),
    (SELECT concat(count(*), '.', sum(hashtext(concat(k.oid, ' ', k.xmin))::bigint))
        FROM pg_constraint k JOIN t ON t.oid = k.conrelid),
    (SELECT concat(count(*), '.', sum(hashtext(concat(objoid, ' ', objsubid, ' ', d.xmin))::bigint))
        FROM pg_description d JOIN t ON t.oid = d.objoid WHERE d.classoid = 'pg_class'::regclass)
)";

/// How the tables look now. The same as before when nothing changed.
pub async fn mark(db: &Db) -> Result<String> {
    Ok(db.value(Sql::raw(MARK)).await?)
}

/// Makes `pb.tables` what the tables are now.
pub async fn follow(db: &Db) -> Result<()> {
    let tx = db.begin().await?;
    tx.script(FOLLOW).await?;
    let changed = tx
        .all::<Record>(sql!(
            "SELECT t.name, t.settings, t.columns, p.columns
            FROM pb.tables t JOIN pb.present p USING (oid)
            WHERE t.columns IS DISTINCT FROM p.columns"
        ))
        .await?;
    for row in changed {
        let (name, settings): (String, Value) = (row.get(0), row.get(1));
        let (before, now): (Option<Value>, Value) = (row.get(2), row.get(3));
        let settings = match before.map(|before| Moved::between(&before, &now)) {
            Some(moved) if !moved.nothing() => columns_moved(&tx, &name, settings, &moved).await?,
            _ => settings,
        };
        tx.run(sql!(
            "UPDATE pb.tables SET settings = {settings}, columns = {now}, updated_at = now()
            WHERE name = {name}"
        ))
        .await?;
    }
    tx.commit().await?;
    Ok(())
}

/// What happened to the columns that were there.
#[derive(Default)]
struct Moved {
    renamed: Renames,
    gone: BTreeSet<String>,
}

impl Moved {
    fn between(before: &Value, now: &Value) -> Self {
        let mut moved = Self::default();
        for (number, old) in before.as_object().into_iter().flatten() {
            let Some(old) = old.as_str() else { continue };
            match now[number].as_str() {
                Some(new) if new == old => {}
                Some(new) => {
                    moved.renamed.insert(old.to_owned(), new.to_owned());
                }
                None => {
                    moved.gone.insert(old.to_owned());
                }
            }
        }
        moved
    }

    fn nothing(&self) -> bool {
        self.renamed.is_empty() && self.gone.is_empty()
    }
}

/// A table's settings after its columns got other names or went.
///
/// A policy that looked at a column that went is left as it is: it lets nobody in, and says why
/// (`Table::problems`). A hidden column stays on the list too, so that one put back under its
/// name is not suddenly shown.
async fn columns_moved(
    db: &dyn Executor,
    table: &str,
    settings: Value,
    moved: &Moved,
) -> Result<Value> {
    let Ok(mut s) = serde_json::from_value::<TableSettings>(settings.clone()) else {
        return Ok(settings);
    };
    let new = |field: &String| moved.renamed.get(field).unwrap_or(field).clone();
    s.search = s.search.iter().filter(|f| !moved.gone.contains(*f)).map(new).collect();
    s.hidden = s.hidden.iter().map(new).collect();
    s.readonly = s.readonly.iter().map(new).collect();
    s.owner_field = s.owner_field.as_ref().filter(|f| !moved.gone.contains(*f)).map(new);
    for rule in s.operations.values_mut() {
        if let Rule::Policy(policy) = rule {
            rename_in_policy(policy, &moved.renamed);
        }
    }
    if !moved.renamed.is_empty() {
        rename_in_own_policies(db, table, &s, &moved.renamed).await?;
    }
    serde_json::to_value(&s).map_err(Error::internal)
}

/// The policies with a name of their own that only this table uses follow its columns. One that
/// others use too stays: it may be right for them.
async fn rename_in_own_policies(
    db: &dyn Executor,
    table: &str,
    settings: &TableSettings,
    renamed: &Renames,
) -> Result<()> {
    let policies = super::load::load_policies(db).await?;
    let mut mine = BTreeSet::new();
    used(settings, &policies, &mut mine);
    if mine.is_empty() {
        return Ok(());
    }
    let mut others = BTreeSet::new();
    let rest =
        db.all::<Record>(sql!("SELECT settings FROM pb.tables WHERE name <> {table}")).await?;
    for row in rest {
        if let Ok(other) = serde_json::from_value(row.get(0)) {
            used(&other, &policies, &mut others);
        }
    }
    let elsewhere: Vec<String> = db.values(sql!("SELECT policy FROM pb.policy_uses")).await?;
    for name in &elsewhere {
        with_inner(name, &policies, &mut others);
    }
    for name in mine.difference(&others) {
        let before: Value =
            db.value(sql!("SELECT condition FROM pb.policies WHERE name = {name}")).await?;
        let mut now = before.clone();
        rename_in_policy(&mut now, renamed);
        if now != before {
            db.run(sql!(
                "UPDATE pb.policies SET condition = {now}, updated_at = now() WHERE name = {name}"
            ))
            .await?;
        }
    }
    Ok(())
}

/// The named policies a table's rules come to, also through one another.
fn used(settings: &TableSettings, policies: &Policies, found: &mut BTreeSet<String>) {
    for rule in settings.operations.values() {
        let Rule::Policy(policy) = rule else { continue };
        for name in Cond::read(policy).iter().flat_map(Cond::policies) {
            with_inner(name, policies, found);
        }
    }
}

fn with_inner(name: &str, policies: &Policies, found: &mut BTreeSet<String>) {
    let Some(condition) = policies.get(name) else { return };
    if found.insert(name.to_owned()) {
        for inner in condition.policies() {
            with_inner(inner, policies, found);
        }
    }
}
