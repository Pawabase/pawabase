//! The functions themselves: writing one, deploying a change to it, and deleting it.

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use kernel::app::audit;
use kernel::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::deploy::build_refused;
use crate::names;
use crate::state::{Access, FUNCTIONS, LISTENING, missing, of};
use crate::store::functions::{FUNCTION, TODAY, find_function, save_version};
use crate::store::page::{Filters, Page};

/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Asked {
    pub q: Option<String>,
}
/// What a new function is made from. A change sends the same, without the name.
#[derive(Deserialize)]
pub struct New {
    pub name: String,
    #[serde(flatten)]
    pub rest: Change,
}
/// What can be changed. What is left out stays as it is.
#[derive(Deserialize)]
pub struct Change {
    pub source: Option<String>,
    pub access: Option<Access>,
    pub admin: Option<bool>,
    pub sql: Option<bool>,
    pub timeout: Option<i32>,
    pub description: Option<String>,
    /// Versions to use in place of the ones it has: `{"zod": "3.23.8"}`, or `latest`.
    pub packages: Option<BTreeMap<String, String>>,
}
impl Change {
    /// Refuses settings no function can have.
    pub fn check(&self, app: &App) -> Result<()> {
        let most = app.settings.functions.time.as_secs() as i32;
        if self.timeout.is_some_and(|t| !(1..=most).contains(&t)) {
            return Err(
                Error::invalid(format!("A function may take 1 to {most} seconds."))
                    .code("invalid_timeout"),
            );
        }
        if self.description.as_ref().is_some_and(|d| d.len() > 2000) {
            return Err(Error::invalid("The description is too long."));
        }
        if let Some(Access::Roles(roles)) = &self.access
            && (roles.is_empty()
                || roles.len() > 50
                || roles.iter().any(|r| r.is_empty() || r.len() > 100))
        {
            return Err(
                Error::invalid("Say which roles may call it: 1 to 50.").code("invalid_access")
            );
        }
        Ok(())
    }
    /// What the audit log keeps of a change: what the function may do, never its code.
    pub fn allows(&self) -> Value {
        json!({
            "access": self.access,
            "admin": self.admin,
            "sql": self.sql,
            "timeout": self.timeout
        })
    }
}

/// `GET …/functions`: a page of them, with how often each ran today.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(page): Query<Page>,
    Query(asked): Query<Asked>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add(
        "position(lower($) IN lower(f.name || ' ' || f.description)) > 0",
        asked.q,
    );
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!(
                "SELECT f.name, {FUNCTION} || {TODAY} AS row FROM \
             fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = \
             f.version WHERE {{}}"
            ),
            "name",
            &filters,
        )
        .await?,
    ))
}

/// `GET …/functions/{name}`: one, with its source.
pub async fn one(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(name): Path<String>,
) -> Result<Json<Value>> {
    Ok(Json(find_function(&app, &name).await?))
}
/// `POST …/functions`: builds the code and deploys it as version 1.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(New { name, rest }): Json<New>,
) -> Result<(StatusCode, Json<Value>)> {
    names::name(&name)?;
    if name == "check" {
        return Err(Error::invalid("That name is ours.").code("invalid_name"));
    }
    rest.check(&app)?;
    let functions = of(&app)?;
    let source = rest
        .source
        .as_deref()
        .ok_or_else(|| Error::invalid("Send the function's source."))?;
    let taken = || Error::conflict(format!("The name {name} is taken.")).code("already_exists");
    if app
        .db()
        .await?
        .query_opt("SELECT 1 FROM fn.functions WHERE name = $1", &[&name])
        .await?
        .is_some()
    {
        return Err(taken());
    }
    let built = functions
        .builder
        .build(
            source,
            &rest.packages.clone().unwrap_or_default(),
            &BTreeMap::new(),
        )
        .await
        .map_err(build_refused)?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let most = app.settings.functions.time.as_secs() as i32;
    let made = tx
        .execute(
            "INSERT INTO fn.functions (name, description, access, admin, \
             sql, timeout, version) VALUES ($1, $2, $3, $4, $5, $6, 1) ON CONFLICT DO NOTHING",
            &[
                &name,
                &rest.description.clone().unwrap_or_default(),
                &rest.access.as_ref().map_or(json!("key"), |a| json!(a)),
                &rest.admin.unwrap_or(false),
                &rest.sql.unwrap_or(false),
                &rest.timeout.unwrap_or(most),
            ],
        )
        .await?;
    if made == 0 {
        return Err(taken());
    }
    save_version(&tx, &ctx, &name, 1, source, &built, "").await?;
    audit(&tx, &ctx, "function.created", &name, rest.allows()).await?;
    tx.commit().await?;
    functions.changed(&app, FUNCTIONS).await?;
    Ok((StatusCode::CREATED, Json(find_function(&app, &name).await?)))
}

/// `PATCH …/functions/{name}`: deploys when there is new code or other package versions.
pub async fn change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
    Json(new): Json<Change>,
) -> Result<Json<Value>> {
    new.check(&app)?;
    let functions = of(&app)?;
    let mut built = None;
    if new.source.is_some() || new.packages.is_some() {
        let row = app
            .db()
            .await?
            .query_opt(
                "SELECT v.source, v.packages, v.lock FROM fn.functions f \
             JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE f.name \
             = $1",
                &[&name],
            )
            .await?
            .ok_or_else(|| missing(&name))?;
        let source = new.source.clone().unwrap_or_else(|| row.get(0));
        let read = |i: usize| {
            serde_json::from_value::<BTreeMap<String, String>>(row.get(i)).unwrap_or_default()
        };
        let (mut pins, lock) = (read(1), read(2));
        pins.extend(new.packages.clone().unwrap_or_default());
        built = Some((
            functions
                .builder
                .build(&source, &pins, &lock)
                .await
                .map_err(build_refused)?,
            source,
        ));
    }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    // two deploys at once: one after the other
    let version: i32 = tx
        .query_opt(
            "SELECT version FROM fn.functions WHERE name = $1 FOR UPDATE",
            &[&name],
        )
        .await?
        .ok_or_else(|| missing(&name))?
        .get(0);
    if let Some((built, source)) = &built {
        save_version(&tx, &ctx, &name, version + 1, source, built, "").await?;
    }
    tx.execute(
        "UPDATE fn.functions SET description = coalesce($2, \
             description), access = coalesce($3, access), admin = coalesce($4, admin), sql = \
             coalesce($5, sql), timeout = coalesce($6, timeout), version = $7, updated_at = \
             now() WHERE name = $1",
        &[
            &name,
            &new.description,
            &new.access.as_ref().map(|a| json!(a)),
            &new.admin,
            &new.sql,
            &new.timeout,
            &(version + i32::from(built.is_some())),
        ],
    )
    .await?;
    audit(
        &tx,
        &ctx,
        if built.is_some() {
            "function.deployed"
        } else {
            "function.changed"
        },
        &name,
        new.allows(),
    )
    .await?;
    tx.commit().await?;
    functions.changed(&app, FUNCTIONS).await?;
    Ok(Json(find_function(&app, &name).await?))
}

/// `DELETE …/functions/{name}`: also cancels its waiting runs. Webhooks that ran it stay, without
/// a function.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
) -> Result<StatusCode> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    if tx
        .execute("DELETE FROM fn.functions WHERE name = $1", &[&name])
        .await?
        == 0
    {
        return Err(missing(&name));
    }
    tx.execute(
        "UPDATE pb.jobs SET state = 'cancelled', finished_at = now() \
             WHERE kind = 'function' AND target = $1 AND state = 'waiting'",
        &[&name],
    )
    .await?;
    tx.execute(
        "UPDATE fn.sources SET function = NULL WHERE function = $1",
        &[&name],
    )
    .await?;
    audit(&tx, &ctx, "function.deleted", &name, json!({})).await?;
    tx.commit().await?;
    let functions = of(&app)?;
    functions.changed(&app, FUNCTIONS).await?;
    functions.changed(&app, LISTENING).await?;
    Ok(StatusCode::NO_CONTENT)
}
