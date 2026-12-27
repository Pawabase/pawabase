//! The SQL, in the words of each database. `{}` stands where a value goes.
//!
//! SQLite stands last in each `match`, as the plainest of the three.
//!
//! Lists of jobs go as one JSON value, so each statement has one text however many jobs it is
//! about, and stays prepared.

use super::rows::{CLAIMS, ENDS, IDS, NEW, rows};
use ax1s_db::{Bind, Engine, Sql};

/// A change of jobs that are found first, skipping those someone else is changing right now.
/// Two servers so never wait for each other.
pub struct Pick {
    /// MySQL cannot return what it changed: there this finds the jobs, and `change` changes them.
    pub find: Option<String>,
    pub change: String,
}

pub struct Words {
    engine: Engine,
    table: String,
    pub push: String,
    pub push_unique: String,
    pub same_keys: String,
    pub take: Pick,
    pub wake: Pick,
    pub lost: Pick,
    pub extend: Pick,
    pub done: String,
    pub change: String,
    pub held: String,
    pub next: String,
    pub clean: String,
    pub replay: String,
    pub entry: String,
}

/// What goes where the braces are.
pub type Given = dyn Bind + Sync;

/// Puts the values where the braces are.
pub fn fill(words: &str, values: &[&Given]) -> Sql {
    let mut parts = words.split("{}");
    let mut sql = Sql::raw(parts.next().unwrap_or_default());
    for (value, part) in values.iter().zip(parts) {
        value.bind(&mut sql);
        sql.text(part);
    }
    sql
}

const TAKEN: &str = "id, turn, attempt, name, payload, tries, timeout, place";

impl Words {
    pub fn new(engine: Engine, table: &str) -> Self {
        let mysql = engine == Engine::MySql;
        let now = match engine {
            Engine::Postgres => "(extract(epoch from statement_timestamp()) * 1000)::bigint",
            Engine::MySql => "cast(unix_timestamp(now(3)) * 1000 as signed)",
            _ => "cast(unixepoch('subsec') * 1000 as integer)",
        };
        // SQLite has one writer at a time, so there is nobody to skip.
        let skip = if engine == Engine::Sqlite { "" } else { " for update of q skip locked" };
        let (ids, claims) = (rows(engine, IDS), rows(engine, CLAIMS));

        // `find` gives the ids, as `found`; in MySQL with `also`, what else is wanted.
        let pick = |also: &str, find: &str, set: &str, returning: &str| {
            if mysql {
                return Pick {
                    find: Some(format!("select {also} from {find}{skip}")),
                    change: format!("update {table} as q join {ids} on q.id = j.id set {set}"),
                };
            }
            Pick {
                find: None,
                change: format!(
                    "with picked as (select q.id as found from {find}{skip}) \
                     update {table} as q set {set} from picked where q.id = picked.found \
                     returning {returning}"
                ),
            }
        };

        let start = format!("coalesce(j.start, {now} + j.wait)");
        let push = format!(
            "insert into {table} (id, queue, name, state, place, due, turn, attempt, tries, \
             timeout, unique_key, payload, error) \
             select j.id, j.queue, j.name, case when {start} > {now} then 1 else 0 end, j.place, \
             {start}, 0, 0, j.tries, j.timeout, j.unique_key, j.payload, '' \
             from {} where 1 = 1",
            rows(engine, NEW)
        );
        // In the order of the keys, so that two servers do not wait for each other.
        // A key that is there gives its job back, and is locked until that is certain.
        let push_unique = if mysql {
            format!("{push} order by j.unique_key on duplicate key update error = {table}.error")
        } else {
            format!(
                "{push} order by j.unique_key on conflict (unique_key) do update set unique_key = excluded.unique_key \
                 returning id, unique_key"
            )
        };

        let due = |state: u8| {
            format!(
                "{table} as q where q.state = {state} and q.due <= {now} order by q.due limit 1000"
            )
        };
        let ends = rows(engine, ENDS);
        let changes = format!(
            "state = j.goes, due = {now} + j.wait, error = coalesce(j.why, q.error), \
             attempt = q.attempt - j.back, \
             unique_key = case when j.goes = 3 then null else q.unique_key end"
        );
        let held = "q.id = j.id and q.turn = j.turn and q.state = 2";

        Self {
            engine,
            table: table.into(),
            push_unique,
            push,
            same_keys: format!(
                "select q.id, q.unique_key from {table} as q join {ids} on q.unique_key = j.id \
                 for update of q"
            ),
            take: pick(
                "q.id, q.turn + 1, q.attempt + 1, q.name, q.payload, q.tries, q.timeout, q.place",
                &format!(
                    "{table} as q where q.state = 0 and q.queue = {{}} and q.name in ({{}}) \
                     order by q.place, q.id limit {{}}"
                ),
                &format!(
                    "state = 2, turn = q.turn + 1, attempt = q.attempt + 1, due = {now} + {{}}"
                ),
                TAKEN,
            ),
            wake: pick("q.id", &due(1), "state = 0", "id"),
            lost: pick(
                "q.id",
                &due(2),
                &format!(
                    "error = case when q.attempt >= q.tries then {{}} else q.error end, \
                     unique_key = case when q.attempt >= q.tries then null else q.unique_key end, \
                     due = {now}, state = case when q.attempt >= q.tries then 3 else 0 end"
                ),
                "id",
            ),
            extend: pick(
                "q.id, q.turn",
                &format!("{table} as q join {claims} on {held}"),
                &format!("due = {now} + {{}}"),
                "id, turn",
            ),
            done: match engine {
                Engine::Postgres => format!("delete from {table} as q using {claims} where {held}"),
                Engine::MySql => format!("delete q from {table} as q join {claims} on {held}"),
                _ => format!(
                    "delete from {table} where state = 2 and (id, turn) in \
                     (select j.id, j.turn from {claims})"
                ),
            },
            change: if mysql {
                format!("update {table} as q join {ends} on {held} set {changes}")
            } else {
                format!("update {table} as q set {changes} from {ends} where {held}")
            },
            held: format!("select q.id, q.turn from {table} as q join {claims} on {held}"),
            next: format!(
                "select (select min(due) from {table} where state = 1), \
                 (select min(due) from {table} where state = 2), {now}"
            ),
            clean: format!("delete from {table} where state = 3 and due < {now} - {{}}"),
            replay: format!(
                "update {table} set state = 0, attempt = 0, due = {now} where state = 3"
            ),
            entry: format!(
                "select id, name, queue, state, payload, place, attempt, tries, error, due \
                 from {table} where "
            ),
        }
    }

    /// The table and its indexes. Every query finds its jobs in one of them, in order.
    pub fn create(&self) -> String {
        let table = &self.table;
        let index = table.rsplit('.').next().unwrap_or(table);
        let (word, text, end) = match self.engine {
            Engine::Postgres => (
                "text collate \"C\"",
                "text",
                // Rows come and go all the time: clean up early, and leave room for changes.
                " with (fillfactor = 80, autovacuum_vacuum_scale_factor = 0.02, \
                 autovacuum_analyze_scale_factor = 0.02, autovacuum_vacuum_cost_delay = 0)",
            ),
            Engine::MySql => {
                ("varchar(512)", "longtext", ") character set utf8mb4 collate utf8mb4_0900_bin")
            }
            _ => ("text", "text", ""),
        };
        let id = if self.engine == Engine::MySql { "char(26)" } else { word };
        let name = if self.engine == Engine::MySql { "varchar(100)" } else { word };
        let columns = format!(
            "id {id} not null primary key, queue {name} not null, name {name} not null, \
             state smallint not null, place smallint not null, due bigint not null, \
             turn int not null, attempt int not null, tries int not null, timeout bigint, \
             unique_key {word}, payload {text} not null, error {text} not null"
        );
        if self.engine == Engine::MySql {
            return format!(
                "create table if not exists {table} ({columns}, \
                 unique key {index}_unique (unique_key), \
                 key {index}_ready (state, queue, place, id), key {index}_due (state, due){end}"
            );
        }
        // SQLite wants the schema at the index, Postgres at the table.
        let (at, on) = match (self.engine, table.rsplit_once('.')) {
            (Engine::Sqlite, Some((schema, table))) => (format!("{schema}."), table),
            _ => (String::new(), table.as_str()),
        };
        format!(
            "create table if not exists {table} ({columns}){end};\n\
             create unique index if not exists {at}{index}_unique on {on} (unique_key);\n\
             create index if not exists {at}{index}_ready on {on} (queue, place, id) where state = 0;\n\
             create index if not exists {at}{index}_due on {on} (state, due) where state > 0;\n\
             create index if not exists {at}{index}_failed on {on} (id) where state = 3;"
        )
    }

    /// Fails when the table is not there.
    pub fn check(&self) -> Sql {
        Sql::raw(format!("select id, unique_key, place from {} where 1 = 0", self.table))
    }

    pub fn counts(&self) -> Sql {
        Sql::raw(format!("select state, count(*) from {} group by state", self.table))
    }

    pub fn delete(&self) -> String {
        format!("delete from {}", self.table)
    }
}
