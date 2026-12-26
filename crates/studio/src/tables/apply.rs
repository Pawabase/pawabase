//! Making a table what its definition says.
//!
//! Everything a change does to the database is one transaction. What the definition says about access is written after it, by the data API; when that is
//! refused the change is undone again, so a table is never left half one thing and half another.

use axum::http::StatusCode;
use kernel::app::Changed;
use kernel::db::SQL_ROLE;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::request::encode;
use crate::tables::history::{Entry, undo, write_down};
use crate::tables::shape::{Change, table_name};
use crate::tables::{missing, shape};

/// Runs a plan, all or none.
///
/// It waits five seconds for the table at most: a change that waits holds up every request behind it. The errors people can do something about are said in
/// their own words.
pub async fn carry_out(studio: &Studio, table: &str, statements: &[String]) -> Result<()> {
    let mut client = studio.db().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    for sql in statements {
        tx.batch_execute(sql).await.map_err(|e| {
            match e.code().map(|c| c.code().to_owned()).as_deref() {
                Some("55P03") => {
                    Error::conflict("The table is busy. Try again in a moment.").code("try_again")
                }
                Some("23502") => Error::invalid(format!(
                    "{} has rows without a value. Give it a default, or fill them first.",
                    e.as_db_error()
                        .and_then(|d| d.column())
                        .unwrap_or("The column")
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
    if tx
        .query_one("SELECT to_regclass($1) IS NOT NULL", &[&table_name(table)])
        .await?
        .get(0)
    {
        tx.batch_execute(&format!(
            "ALTER TABLE {} OWNER TO {SQL_ROLE}",
            table_name(table)
        ))
        .await?;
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
        return Err(Error::invalid(
            "A table keeps its name: programs use it by that.",
        ));
    }
    save(studio, name, wanted, false).await
}

/// Makes the table what the definition says, and gives it its access.
///
/// A change that loses data is not done at first: the answer is a conflict that lists what would be lost, and the page sends the table's name as `confirm`
/// when somebody read that.
pub async fn save(studio: &Studio, name: &str, body: Value, new: bool) -> Result<Answer> {
    let confirm = body["confirm"].as_str().map(str::to_owned);
    let mut wanted = shape::complete(body, name)?;
    for own in ["confirm", "provision_table", "apply_schema"] {
        wanted.as_object_mut().expect("checked").remove(own);
    }
    let catalog = studio.app.catalog();
    let there = catalog.tables.get(name).cloned();
    if new && there.as_ref().is_some_and(|t| t.exposed) {
        return Err(
            Error::conflict(format!("There is a table called \"{name}\" already."))
                .code("already_exists"),
        );
    }
    let id = kernel::id();
    let kept = studio.kept_one("table", name).await?;
    // what is there already is only taken in, not changed, the first time
    let before = match &there {
        Some(t) if t.exposed => Some(shape::define(t, kept.as_ref())),
        _ => None,
    };
    let changes = match (&there, &before) {
        (Some(t), Some(old)) => shape::plan(&catalog, t, old, &wanted, &id.to_lowercase())?,
        (Some(_), None) => vec![],
        (None, _) if new => shape::create(&catalog, &wanted)?,
        (None, _) => return Err(missing(name)),
    };
    if changes.iter().any(|c| !c.safe) && confirm.as_deref() != Some(name) {
        let list: Vec<Value> = changes
            .iter()
            .filter(|c| !c.safe)
            .map(Change::view)
            .collect();
        return Ok(Answer::With(
            StatusCode::CONFLICT,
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
        .audit(
            if new {
                "resources.created"
            } else {
                "resources.updated"
            },
            name,
            json!({}),
        )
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
