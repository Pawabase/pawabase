//! What tables there are, what of them the API serves, and the policies: read once, held in memory, read again when something changes.

use std::collections::{BTreeMap, HashMap};
use deadpool_postgres::GenericClient;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use crate::policy::{Cond, Fields, Policies};

#[derive(Default)]
pub struct Catalog { pub tables: HashMap<String, Table>, pub policies: Policies }

#[derive(Clone, Debug, Serialize)]
pub struct Table {
    pub name: String,
    pub columns: Vec<Column>,
    pub primary_key: Option<String>,
    pub links: Vec<Link>,
    /// About how many rows, as Postgres last counted.
    pub rows: i64,
    pub bytes: i64,
    /// Whether the API serves it.
    pub exposed: bool,
    pub settings: TableSettings,
    #[serde(skip)] pub rules: Rules,
}
#[derive(Clone, Debug, Serialize)]
pub struct Column { pub name: String, #[serde(rename = "type")] pub ty: String, pub nullable: bool, pub default: Option<String>, pub generated: bool, pub unique: bool, pub comment: Option<String> }
/// `column` points at `table.to`.
#[derive(Clone, Debug, Serialize)]
pub struct Link { pub column: String, pub table: String, pub to: String }

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TableSettings {
    pub operations: BTreeMap<Operation, Rule>,
    /// Filled with the caller's id when a row is made, and never taken from what they send.
    pub owner_field: Option<String>,
    /// Whether changes become events, for realtime, functions and webhooks.
    pub events: bool,
    /// The fields `?q=` looks in.
    pub search: Vec<String>,
    /// Fields only a secret key sees.
    pub hidden: Vec<String>,
    /// Fields only a secret key may write.
    pub readonly: Vec<String>,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Operation { List, Get, Create, Update, Delete }
impl Operation { pub const ALL: [Self; 5] = [Self::List, Self::Get, Self::Create, Self::Update, Self::Delete]; }
/// `false` turns an operation off; a policy is a name or a condition.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Rule { Off(bool), Policy(Value) }
/// The settings' policies, read. What is not there is not allowed without a secret key.
#[derive(Clone, Debug, Default)]
pub struct Rules(HashMap<Operation, Cond>);
impl Rules { pub fn of(&self, operation: Operation) -> Option<&Cond> { self.0.get(&operation) } }
impl TableSettings {
    pub fn rules(&self) -> Result<Rules, crate::policy::PolicyError> {
        let mut rules = HashMap::new();
        for (operation, rule) in &self.operations {
            match rule { Rule::Off(false) => {}, Rule::Off(true) => return Err(crate::policy::PolicyError("an operation is false, or a policy".into())), Rule::Policy(p) => { rules.insert(*operation, Cond::read(p)?); } }
        }
        Ok(Rules(rules))
    }
}
impl Table {
    pub fn column(&self, name: &str) -> Option<&Column> { self.columns.iter().find(|c| c.name == name) }
}
impl Fields for Table { fn type_of(&self, field: &str) -> Option<&str> { self.column(field).map(|c| c.ty.as_str()) } }

const TABLES: &str = "
SELECT c.relname, c.reltuples::bigint, pg_total_relation_size(c.oid)::bigint, t.settings,
  (SELECT jsonb_agg(jsonb_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull, 'default', pg_get_expr(d.adbin, d.adrelid),
     'generated', a.attgenerated <> '' OR a.attidentity = 'a', 'comment', col_description(c.oid, a.attnum),
     'unique', EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.oid AND i.indisunique AND i.indnkeyatts = 1 AND i.indkey[0] = a.attnum AND i.indpred IS NULL)) ORDER BY a.attnum)
   FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),
  (SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0] WHERE i.indrelid = c.oid AND i.indisprimary AND i.indnkeyatts = 1),
  (SELECT jsonb_agg(jsonb_build_object('column', a.attname, 'table', f.relname, 'to', b.attname) ORDER BY a.attnum)
   FROM pg_constraint k JOIN pg_class f ON f.oid = k.confrelid AND f.relnamespace = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.conkey[1]
   JOIN pg_attribute b ON b.attrelid = f.oid AND b.attnum = k.confkey[1] WHERE k.conrelid = c.oid AND k.contype = 'f' AND cardinality(k.conkey) = 1)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace LEFT JOIN pb.tables t ON t.name = c.relname
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition ORDER BY c.relname";

impl Catalog {
    pub async fn load(client: &impl GenericClient) -> anyhow::Result<Self> {
        let mut policies = Policies::new();
        for row in client.query("SELECT name, condition FROM pb.policies", &[]).await? {
            let name: String = row.get(0);
            // one that cannot be read is left out, and what names it is refused
            match Cond::read(&row.get::<_, Value>(1)) { Ok(cond) => { policies.insert(name, cond); } Err(error) => tracing::error!(name, %error, "a stored policy cannot be read") }
        }
        let mut tables = HashMap::new();
        for row in client.query(TABLES, &[]).await? {
            #[derive(Deserialize)] struct C { name: String, r#type: String, nullable: bool, default: Option<String>, generated: bool, unique: bool, comment: Option<String> }
            #[derive(Deserialize)] struct L { column: String, table: String, to: String }
            let name: String = row.get(0);
            let columns: Vec<C> = row.get::<_, Option<Value>>(4).map(serde_json::from_value).transpose()?.unwrap_or_default();
            let links: Vec<L> = row.get::<_, Option<Value>>(6).map(serde_json::from_value).transpose()?.unwrap_or_default();
            let stored: Option<Value> = row.get(3);
            let settings: TableSettings = stored.clone().map(serde_json::from_value).transpose().unwrap_or_else(|error| { tracing::error!(name, %error, "a table's settings cannot be read"); None }).unwrap_or_default();
            let rules = settings.rules().unwrap_or_else(|error| { tracing::error!(name, %error, "a table's policies cannot be read"); Rules::default() });
            tables.insert(name.clone(), Table {
                name, rows: row.get::<_, i64>(1).max(0), bytes: row.get(2), exposed: stored.is_some(), settings, rules, primary_key: row.get(5),
                columns: columns.into_iter().map(|c| Column { name: c.name, ty: c.r#type, nullable: c.nullable, default: c.default, generated: c.generated, unique: c.unique, comment: c.comment }).collect(),
                links: links.into_iter().map(|l| Link { column: l.column, table: l.table, to: l.to }).collect(),
            });
        }
        Ok(Self { tables, policies })
    }
    /// A table the API serves.
    pub fn table(&self, name: &str) -> crate::Result<&Table> { self.tables.get(name).filter(|t| t.exposed).ok_or_else(|| crate::Error::not_found(format!("There is no table called \"{name}\"."))) }
}
