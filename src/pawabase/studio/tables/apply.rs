//! Making a table what its definition says.
//!
//! Everything a change does to the database is one transaction. What the definition says about access is written after it, by the data API; when that is
//! refused the change is undone again, so a table is never left half one thing and half another.

use crate::engine::app::Changed;
use crate::engine::catalog::Table;
use crate::engine::db::SQL_ROLE;
use crate::engine::{Error, Result};
use ax1s_db::{Refused, sql};
use ax1s_http::Status;
use serde_json::{Value, json};

use crate::studio::answer::Answer;
use crate::studio::client::Studio;
use crate::studio::request::encode;
use crate::studio::tables::history::{Entry, undo, write_down};
use crate::studio::tables::shape::{Change, table_name};
use crate::studio::tables::{missing, shape};

/// Runs a plan, all or none.
///
/// It waits five seconds for the table at most: a change that waits holds up every request behind it. The errors people can do something about are said in
/// their own words.
pub async fn carry_out(studio: &Studio, table: &str, statements: &[String]) -> Result<()> {
    let db = studio.db();
    let tx = db.begin().await?;
    tx.script("SET LOCAL lock_timeout = '5s'").await?;
    for sql in statements {
        tx.script(sql).await.map_err(|e| {
            let said = e.downcast_ref::<Refused>();
            match said.map(|said| said.code.as_str()) {
                Some("55P03") => {
                    Error::conflict("The table is busy. Try again in a moment.").code("try_again")
                }
                Some("23502") => Error::invalid(format!(
                    "{} has rows without a value. Give it a default, or fill them first.",
                    said.and_then(|said| said.column.as_deref()).unwrap_or("The column")
                )),
                Some("23505") => {
                    Error::conflict("Some rows have the same value, so it cannot be unique.")
                        .code("conflict")
                }
                _ => e.into(),
            }
        })?;
    }
    // everything in the project's tables belongs to the role that serves them
    if tx.value(sql!("SELECT to_regclass({table_name(table)}) IS NOT NULL")).await? {
        tx.script(&format!("ALTER TABLE {} OWNER TO {SQL_ROLE}", table_name(table))).await?;
    }
    tx.commit().await?;
    studio.app.changed(Changed::Catalog).await
}

/// `PUT` sends a whole definition, `PATCH` only what is different.
pub async fn change(studio: &Studio, method: &str, name: &str, body: Value) -> Result<Answer> {
    let mut wanted = studio.definition(name).await?;
    if method == "PATCH" {
        if let (Some(wanted), Some(new)) = (wanted.as_object_mut(), body.as_object()) {
            for (key, value) in new {
                wanted.insert(key.clone(), value.clone());
            }
        }
    } else {
        wanted = body;
    }
    if wanted["name"].as_str().is_some_and(|new| new != name) {
        return Err(Error::invalid("A table keeps its name: programs use it by that."));
    }
    save(studio, name, wanted, false).await
}

/// Makes the table what the definition says, and gives it its access.
///
/// A change that loses data is not done at first: the answer is a conflict that lists what would be lost, and the page sends the table's name as `confirm`
/// when somebody read that.
pub async fn save(studio: &Studio, name: &str, body: Value, new: bool) -> Result<Answer> {
    let confirm = body["confirm"].as_str().map(str::to_owned);
    let catalog = studio.app.catalog();
    let there = catalog.tables.get(name).cloned();
    let mut wanted = shape::complete(body, name, there.is_some())?;
    for own in ["confirm", "provision_table", "apply_schema", "problems", "keyless"] {
        wanted.as_object_mut().expect("checked").remove(own);
    }
    let kept = studio.kept_one("table", name).await?;
    // taken in by itself, and nobody has said anything about it yet
    let untouched = |t: &Table| t.exposed && t.settings.operations.is_empty() && kept.is_none();
    if new && there.as_ref().is_some_and(|t| t.exposed && !untouched(t)) {
        return Err(Error::conflict(format!("There is a table called \"{name}\" already."))
            .code("already_exists"));
    }
    let id = crate::engine::id();
    // what is there already is only taken in, not changed, the first time
    let before = match &there {
        Some(t) if t.exposed && !new => Some(shape::define(t, kept.as_ref())),
        _ => None,
    };
    let changes = match (&there, &before) {
        (Some(t), Some(old)) => shape::plan(&catalog, t, old, &wanted, &id.to_lowercase())?,
        (Some(_), None) => vec![],
        (None, _) if new => shape::create(&catalog, &wanted)?,
        (None, _) => return Err(missing(name)),
    };
    if changes.iter().any(|c| !c.safe) && confirm.as_deref() != Some(name) {
        let list: Vec<Value> = changes.iter().filter(|c| !c.safe).map(Change::view).collect();
        return Ok(Answer::With(
            Status::CONFLICT,
            json!({
                "error": "confirm_required",
                "message": "This deletes or rewrites data.",
                "confirm": name,
                "changes": list
            }),
        ));
    }
    let up: Vec<String> = changes.iter().flat_map(|c| c.up.clone()).collect();
    if !up.is_empty() {
        carry_out(studio, name, &up).await?;
    }
    let give = async {
        let now = studio.table(name)?;
        studio
            .ask(
                "PATCH",
                &format!("/rest/v1/manage/tables/{}", encode(name)),
                Some(json!({"settings": shape::settings(&wanted, &now)?})),
            )
            .await
    };
    if let Err(error) = give.await {
        // what it says about access does not fit: nothing of it is done
        let views: Vec<Value> = changes.iter().map(Change::view).collect();
        if !views.is_empty() {
            carry_out(studio, name, &undo(&views)).await?;
        }
        return Err(error);
    }
    studio.keep("table", name, &wanted).await?;
    let now = studio.definition(name).await?;
    if !changes.is_empty() {
        write_down(
            studio,
            Entry {
                name,
                kind: "apply",
                changes: &changes,
                before: before.as_ref(),
                after: Some(&now),
                id,
            },
        )
        .await?;
    }
    studio
        .audit(if new { "resources.created" } else { "resources.updated" }, name, json!({}))
        .await?;
    Ok(now.into())
}

/// Gives a table the access and the description it had, after its columns were put back.
pub async fn settle(studio: &Studio, name: &str, d: &Value) -> Result<()> {
    let now = studio.table(name)?;
    studio
        .ask(
            "PATCH",
            &format!("/rest/v1/manage/tables/{}", encode(name)),
            Some(json!({"settings": shape::settings(d, &now)?})),
        )
        .await?;
    studio.keep("table", name, d).await?;
    Ok(())
}
