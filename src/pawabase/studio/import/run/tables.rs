//! Making the tables, and what is made when their rows are in.

use ax1s_db::{Sql, Tx, sql};
use serde_json::json;

use super::{Move, Went};
use crate::engine::{App, Error, Result, app::Changed, db::SQL_ROLE, policy::ident};
use crate::studio::{
    import::plan::{Plan, Step},
    request::encode,
};

/// What the database said, for a person.
pub(super) fn said(error: ax1s_db::Error) -> String {
    let text = Error::from(error).message;
    if text.is_empty() { "the database refused it".into() } else { text }
}

/// The other project's SQL is somebody else's: it runs as the role that only has the project's own
/// tables. An extension is the one thing that role cannot make.
async fn be(tx: &Tx, step: &Step) -> ax1s_db::Result {
    if step.sql.starts_with("CREATE EXTENSION") {
        tx.script("RESET ROLE").await
    } else {
        tx.script(&format!("SET LOCAL ROLE {SQL_ROLE}")).await
    }
}

/// Runs one statement that may fail without the rest of the transaction.
pub(super) async fn attempt(tx: &Tx, sql: Sql) -> Result<ax1s_db::Result<u64>> {
    tx.script("SAVEPOINT attempt").await?;
    let went = tx.run(sql).await;
    let end = if went.is_ok() { "RELEASE" } else { "ROLLBACK TO" };
    tx.script(&format!("{end} SAVEPOINT attempt")).await?;
    Ok(went)
}

/// Does one. Gives back what went wrong, when it did.
async fn one(tx: &Tx, step: &Step) -> Result<Option<String>> {
    if let Some(unless) = &step.unless
        && tx.value::<bool>(Sql::raw(format!("SELECT {unless}"))).await?
    {
        return Ok(None);
    }
    be(tx, step).await?;
    let done = attempt(tx, Sql::raw(step.sql.clone())).await?;
    Ok(done.err().map(|error| format!("{}: {}", step.about, said(error))))
}

/// Makes everything and takes it back, to see what is in the way.
pub async fn try_out(app: &App, plan: &Plan) -> Result<Vec<String>> {
    let tx = app.db.begin().await?;
    let mut errors = Vec::new();
    for step in &plan.before {
        if let Some(problem) = one(&tx, step).await?
            && step.needed
        {
            errors.push(problem);
        }
    }
    tx.undo().await?;
    let buckets: Vec<String> = plan.buckets.iter().map(|bucket| bucket.name.clone()).collect();
    let taken: Vec<String> =
        app.db.values(sql!("SELECT name FROM files.buckets WHERE name = ANY({buckets})")).await?;
    errors.extend(taken.iter().map(|name| format!("There is a bucket called {name} already.")));
    Ok(errors)
}

impl Move {
    /// All of it at once, or none.
    pub(super) async fn tables(&mut self) -> Result<Went> {
        let app = self.studio.app.clone();
        let made: bool =
            app.db.value(sql!("SELECT made FROM studio.imports WHERE id = {self.id}")).await?;
        if made {
            self.results["definitions"] = json!({"applied": 0});
            return Ok(Went::Done);
        }
        let tx = app.db.begin().await?;
        let mut applied = 0;
        for step in &self.plan.before.clone() {
            match one(&tx, step).await? {
                None => applied += 1,
                Some(problem) if step.needed => return Err(Error::invalid(problem)),
                Some(problem) => self.warn("definitions", problem),
            }
        }
        tx.script("RESET ROLE").await?;
        for role in &self.plan.roles {
            tx.run(sql!(
                "INSERT INTO auth.roles (key, name) VALUES ({role}, {role}) ON CONFLICT DO NOTHING"
            ))
            .await?;
        }
        tx.run(sql!("UPDATE studio.imports SET made = true WHERE id = {self.id}")).await?;
        tx.commit().await?;
        app.changed(Changed::Catalog).await?;
        for table in &self.plan.tables.clone() {
            let path = format!("/rest/v1/manage/tables/{}", encode(&table.name));
            let body = json!({"settings": table.settings, "exposed": true});
            if let Err(error) = self.studio.ask("PATCH", &path, Some(body)).await {
                // its rows still come; without rules only a secret key gets to them
                self.warn("definitions", format!("rules of {}: {}", table.name, error.message));
            }
        }
        for bucket in &self.plan.buckets.clone() {
            let body = Some(bucket.settings.clone());
            if let Err(error) = self.studio.ask("POST", "/storage/v1/manage/buckets", body).await {
                self.warn("definitions", format!("bucket {}: {}", bucket.name, error.message));
            }
        }
        applied += self.plan.buckets.len();
        self.results["definitions"]["applied"] = json!(applied);
        self.progress("definitions", applied as i64, applied as i64);
        Ok(Went::Done)
    }

    /// Links, indexes, and where columns that count go on.
    pub(super) async fn finish(&mut self) -> Result<Went> {
        let app = self.studio.app.clone();
        for table in &self.plan.tables.clone() {
            let full = format!("public.{}", ident(&table.name));
            for column in &table.counted {
                let on = Sql::numbered(
                    format!(
                        "SELECT setval(pg_get_serial_sequence($1, $2), \
                            greatest((SELECT max({}) FROM {full}), 1)::bigint)",
                        ident(column)
                    ),
                    &[&full, column],
                );
                if let Err(error) = app.db.value::<i64>(on).await {
                    self.warn("definitions", format!("{}.{column}: {}", table.name, said(error)));
                }
            }
        }
        let from = self.place.as_u64().unwrap_or(0) as usize;
        for (at, step) in self.plan.after.clone().iter().enumerate().skip(from) {
            let tx = app.db.begin().await?;
            // with one that is there, a second run says it exists
            if let Some(problem) = one(&tx, step).await?
                && !problem.contains("already exists")
            {
                self.warn("definitions", problem);
            }
            tx.commit().await?;
            if std::time::Instant::now() > self.until {
                self.place = json!(at + 1);
                return Ok(Went::On);
            }
        }
        app.changed(Changed::Catalog).await?;
        Ok(Went::Done)
    }
}
