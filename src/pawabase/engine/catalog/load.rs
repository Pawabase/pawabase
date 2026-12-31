//! Reading the catalog: the tables from Postgres's own lists, what is set about them and the
//! policies from ours.
//!
//! What cannot be read is logged and left out, and the rest still works. That is safe because
//! what is not there is not allowed.

use ax1s_db::{Executor, Record, Sql, sql};
use std::collections::HashMap;

use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};

use super::{Catalog, Column, Link, Problem, Rules, Table, TableSettings};
use crate::engine::{
    Caller, Credential, Ctx, Error,
    caller::policy_context,
    policy::{Cond, Policies, PolicyError},
};

/// Every table in the schema `public`, one row each. The columns are those [`table`] reads:
/// name, rows, bytes, our settings, columns, primary key, links, number.
///
/// Our settings are found by the table's number: by its name they could be another's.
///
/// `relkind` `r` is a table and `p` one in parts, whose parts are left out. A key or a link of
/// several columns is left out too: the API has no way to name one.
const TABLES: &str = "
SELECT
    c.relname,
    c.reltuples::bigint,
    pg_total_relation_size(c.oid)::bigint,
    t.settings,
    (
        SELECT jsonb_agg(
            jsonb_build_object(
                'name', a.attname,
                'type', format_type(a.atttypid, a.atttypmod),
                'nullable', NOT a.attnotnull,
                'default', pg_get_expr(d.adbin, d.adrelid),
                'generated', a.attgenerated <> '' OR a.attidentity = 'a',
                'comment', col_description(c.oid, a.attnum),
                'unique', EXISTS (
                    SELECT 1 FROM pg_index i
                    WHERE i.indrelid = c.oid AND i.indisunique AND i.indnkeyatts = 1
                        AND i.indkey[0] = a.attnum AND i.indpred IS NULL
                )
            ) ORDER BY a.attnum
        )
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    ),
    (
        SELECT a.attname
        FROM pg_index i
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0]
        WHERE i.indrelid = c.oid AND i.indisprimary AND i.indnkeyatts = 1
    ),
    (
        SELECT jsonb_agg(
            jsonb_build_object('column', a.attname, 'table', f.relname, 'to', b.attname)
            ORDER BY a.attnum
        )
        FROM pg_constraint k
        JOIN pg_class f ON f.oid = k.confrelid AND f.relnamespace = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.conkey[1]
        JOIN pg_attribute b ON b.attrelid = f.oid AND b.attnum = k.confkey[1]
        WHERE k.conrelid = c.oid AND k.contype = 'f' AND cardinality(k.conkey) = 1
    ),
    c.oid
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pb.tables t ON t.oid = c.oid AND NOT t.off
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
ORDER BY c.relname";

/// A column as the query above builds it.
#[derive(Deserialize)]
struct FoundColumn {
    name: String,
    r#type: String,
    nullable: bool,
    default: Option<String>,
    generated: bool,
    unique: bool,
    comment: Option<String>,
}

/// A link as the query above builds it.
#[derive(Deserialize)]
struct FoundLink {
    column: String,
    table: String,
    to: String,
}

impl Catalog {
    pub async fn load(db: &dyn Executor) -> crate::engine::Result<Self> {
        let policies = load_policies(db).await?;
        let mut tables = HashMap::new();
        for row in db.all::<Record>(Sql::raw(TABLES)).await? {
            let table = table(&row, &policies)?;
            tables.insert(table.name.clone(), table);
        }
        Ok(Self { tables, policies })
    }
}

pub(super) async fn load_policies(db: &dyn Executor) -> crate::engine::Result<Policies> {
    let mut policies = Policies::new();
    let rows = db.all::<Record>(sql!("SELECT name, condition FROM pb.policies")).await?;
    for row in rows {
        let name: String = row.get(0);
        // One that cannot be read is left out, and what names it is refused.
        match Cond::read(&row.get::<_, Value>(1)) {
            Ok(condition) => {
                policies.insert(name, condition);
            }
            Err(error) => tracing::error!(name, %error, "a stored policy cannot be read"),
        }
    }
    Ok(policies)
}

/// A list the query built. Postgres gives null, not an empty list, when there is nothing in it.
fn list<T: DeserializeOwned>(row: &Record, index: usize) -> crate::engine::Result<Vec<T>> {
    let found: Option<Value> = row.get(index);
    let list: Option<Vec<T>> =
        found.map(serde_json::from_value).transpose().map_err(Error::internal)?;
    Ok(list.unwrap_or_default())
}

fn table(row: &Record, policies: &Policies) -> crate::engine::Result<Table> {
    let name: String = row.get(0);
    let stored: Option<Value> = row.get(3);
    let exposed = stored.is_some();
    let settings: TableSettings = stored
        .map(serde_json::from_value)
        .transpose()
        .unwrap_or_else(|error| {
            tracing::error!(name, %error, "a table's settings cannot be read");
            None
        })
        .unwrap_or_default();
    let mut rules = settings.rules().unwrap_or_else(|error| {
        tracing::error!(name, %error, "a table's policies cannot be read");
        Rules::default()
    });
    let columns = list::<FoundColumn>(row, 4)?
        .into_iter()
        .map(|column| Column {
            name: column.name,
            ty: column.r#type,
            nullable: column.nullable,
            default: column.default,
            generated: column.generated,
            unique: column.unique,
            comment: column.comment,
        })
        .collect();
    let links = list::<FoundLink>(row, 6)?
        .into_iter()
        .map(|link| Link { column: link.column, table: link.table, to: link.to })
        .collect();
    let mut table = Table {
        name,
        oid: row.get(7),
        columns,
        primary_key: row.get(5),
        links,
        // -1 until Postgres has counted.
        rows: row.get::<_, i64>(1).max(0),
        bytes: row.get(2),
        exposed,
        settings,
        problems: vec![],
        rules: Rules::default(),
    };
    table.problems = rules
        .close(|policy| decidable(policy, policies, &table))
        .into_iter()
        .map(|(operation, error)| Problem { operation, message: error.0 })
        .collect();
    table.rules = rules;
    Ok(table)
}

/// Whether a policy can be decided about a table's rows as they are now, for whoever asks.
///
/// Not left to the moment it is asked: then `{"not": ...}` about a field that is gone could turn
/// out to be true.
pub fn decidable(policy: &Cond, policies: &Policies, table: &Table) -> Result<(), PolicyError> {
    for field in policy.fields(policies)? {
        if table.column(&field).is_none() {
            return Err(PolicyError(format!(
                "It looks at \"{field}\", which {} does not have.",
                table.name
            )));
        }
    }
    let nobody = Ctx::default().policy_context();
    let someone = Caller { id: crate::engine::id(), ..Default::default() };
    let someone = policy_context(Some(&someone), &Credential::None, json!({}), &json!({}));
    for context in [nobody, someone] {
        policy.to_sql(&context, policies, table, "t", &mut Default::default())?;
    }
    Ok(())
}
