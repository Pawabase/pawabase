//! Copying rows.
//!
//! They travel as JSON that Postgres writes and Postgres reads, and are never looked at here, so
//! that a number with thirty digits stays one. A table is read in stretches of its pages, which
//! needs no key and costs the same at its end as at its start.

use ax1s_db::{Record, Sql, sql};
use serde_json::{Value, json};

use super::{
    Move, Went,
    tables::{attempt, said},
};
use crate::engine::{Result, db::SQL_ROLE, policy::ident};

/// About how much is read at once.
const BYTES: i64 = 4 << 20;
/// Rows of one stretch that are tried one by one when the stretch is refused.
const ERRORS: usize = 5;

impl Move {
    pub(super) async fn rows(&mut self, at: usize) -> Result<Went> {
        let table = self.plan.tables[at].clone();
        let full = format!("public.{}", ident(&table.name));
        let db = self.studio.app.db.clone();
        if self.place.is_null() {
            if !self.results["data"].is_array() {
                self.results["data"] = json!([]);
            }
            let mut result = json!({"table": table.name, "read": 0, "copied": 0, "failed": 0});
            let filled = Sql::raw(format!("SELECT EXISTS (SELECT 1 FROM {full})"));
            let skip = table.once && db.value::<bool>(filled).await?;
            if skip {
                result = json!({"table": table.name, "status": "left alone: it has rows, and no key to tell them apart by"});
            }
            self.results["data"].as_array_mut().expect("a list").push(result);
            if skip {
                return Ok(Went::Done);
            }
            self.place = json!({"part": 0, "page": 0});
        }
        let (part, page) = (
            self.place["part"].as_u64().unwrap_or(0) as usize,
            self.place["page"].as_i64().unwrap_or(0),
        );
        let Some((oid, name)) = table.parts.get(part) else { return Ok(Went::Done) };
        let size: Record = self
            .source
            .one(sql!(
                "SELECT pg_relation_size({oid}::bigint::oid::regclass) / 8192, \
                    pg_total_relation_size({oid}::bigint::oid::regclass)"
            ))
            .await?;
        let (pages, bytes): (i64, i64) = (size.get(0), size.get(1));
        if page >= pages {
            self.place = json!({"part": part + 1, "page": 0});
            return Ok(Went::On);
        }
        // long texts are kept beside the pages, so a page can stand for much more than itself
        let stretch = (BYTES / (bytes / pages).max(1)).clamp(1, 512);
        let columns: Vec<String> = table.columns.iter().map(|name| ident(name)).collect();
        // `name` was written by Postgres, quoted where it has to be
        let read = Sql::numbered(
            format!(
                "SELECT coalesce(jsonb_agg(to_jsonb(t)), '[]')::text, count(*) FROM ONLY {name} t \
                    WHERE ctid >= $1::text::tid AND ctid < $2::text::tid"
            ),
            &[&format!("({page},0)"), &format!("({},0)", page + stretch)],
        );
        let found: Record = self.source.one(read).await?;
        let (rows, count): (String, i64) = (found.get(0), found.get(1));
        if count > 0 {
            let list = columns.join(", ");
            let insert = format!("INSERT INTO {full} ({list}) SELECT {list}");
            let whole = format!(
                "{insert} FROM jsonb_populate_recordset(NULL::{full}, $1::text::jsonb) \
                    ON CONFLICT DO NOTHING"
            );
            let single = format!(
                "{insert} FROM jsonb_populate_record(NULL::{full}, $1::text::jsonb -> $2::int) \
                    ON CONFLICT DO NOTHING"
            );
            let tx = db.begin().await?;
            tx.script(&format!("SET LOCAL ROLE {SQL_ROLE}")).await?;
            let all = attempt(&tx, Sql::numbered(whole, &[&rows])).await?;
            let (mut copied, mut problems, mut failed) = (0, Vec::new(), 0);
            match all {
                Ok(made) => copied = made as i64,
                // one of them does not fit: the others still come
                Err(_) => {
                    for at in 0..count as i32 {
                        let sql = Sql::numbered(single.clone(), &[&rows, &at]);
                        match attempt(&tx, sql).await? {
                            Ok(made) => copied += made as i64,
                            Err(error) => {
                                failed += 1;
                                if problems.len() < ERRORS {
                                    problems.push(said(error));
                                }
                            }
                        }
                    }
                }
            }
            tx.commit().await?;
            self.count(count, copied, failed, problems);
            self.progress(&format!("rows:{}", table.name), count, table.rows);
        }
        self.place = json!({"part": part, "page": page + stretch});
        Ok(Went::On)
    }

    fn count(&mut self, read: i64, copied: i64, failed: i64, problems: Vec<String>) {
        let Some(result) = self.results["data"].as_array_mut().and_then(|all| all.last_mut())
        else {
            return;
        };
        for (name, more) in [("read", read), ("copied", copied), ("failed", failed)] {
            result[name] = json!(result[name].as_i64().unwrap_or(0) + more);
        }
        let mut errors: Vec<Value> = result["errors"].as_array().cloned().unwrap_or_default();
        for problem in problems {
            if errors.len() < ERRORS && !errors.contains(&json!(problem)) {
                errors.push(json!(problem));
            }
        }
        result["errors"] = json!(errors);
    }
}
