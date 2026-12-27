//! Templates: writing, publishing and renaming them.

use crate::engine::Json;
use crate::engine::Maybe;
use ax1s_http::{Path, Status, delete, get, post, put};
use std::sync::Arc;

use crate::engine::{Admin, App, Error, Result};
use serde_json::{Value, json};

use crate::mail::templates::{Body, Preview, Publish, ROW, Rename, fill, find, gone, name, note};

/// `POST /mail/v1/manage/mail/render`: what parts look like with some data.
#[post("/mail/v1/manage/mail/render")]
pub async fn preview(_: Admin, Json(p): Json<Preview>) -> Result<Json<Value>> {
    let (subject, html, text) = fill(&p.subject, Some(&p.html), Some(&p.text), &p.data)?;
    Ok(Json(json!({"subject": subject, "html": html, "text": text})))
}

/// `GET /mail/v1/manage/mail-templates`: all of them, by name.
#[get("/mail/v1/manage/mail-templates")]
pub async fn list(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    Ok(Json(json!({
        "data": app.db()
            .await?
            .query(
                &format!("SELECT {ROW} FROM mail.templates t ORDER BY name LIMIT 2000"),
                &[],
            )
            .await?
            .iter()
            .map(|row| row.get::<_, Value>(0))
            .collect::<Vec<_>>(),
    })))
}

/// `GET /mail/v1/manage/mail-templates/{name}`.
#[get("/mail/v1/manage/mail-templates/{name}")]
pub async fn one(app: Arc<App>, _: Admin, name: String) -> Result<Json<Value>> {
    Ok(Json(find(&app.db().await?, &name).await?))
}

/// `POST /mail/v1/manage/mail-templates`: 409 when the name is taken.
#[post("/mail/v1/manage/mail-templates")]
pub async fn create(
    app: Arc<App>,
    ctx: Admin,
    Json(body): Json<Body>,
) -> Result<(Status, Json<Value>)> {
    body.check()?;
    let client = app.db().await?;
    let made = client
        .query_opt(
            &format!(
                "INSERT INTO mail.templates AS t (id, name, description, subject, preheader, \
                    html, \"text\", design, draft, status, category, tags, folder, favorite, \
                    variables) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
                    $14, $15) ON CONFLICT (name) DO NOTHING \
                    RETURNING {ROW}"
            ),
            &[
                &crate::engine::id(),
                &body.name,
                &body.description,
                &body.subject,
                &body.preheader,
                &body.html,
                &body.text,
                &body.design,
                &body.draft,
                &body.status,
                &body.category,
                &body.tags,
                &body.folder,
                &body.favorite,
                &body.variables,
            ],
        )
        .await?
        .ok_or_else(|| {
            Error::conflict(format!("There is a mail template called \"{}\" already.", body.name))
                .code("already_exists")
        })?;
    note(&client, &ctx, "created", &body.name, json!({})).await?;
    Ok((Status::CREATED, Json(made.get(0))))
}

/// `PUT /mail/v1/manage/mail-templates/{name}`: the whole template at once. The name stays:
/// renaming has its own address, since code that sends uses it.
#[put("/mail/v1/manage/mail-templates/{name}")]
pub async fn replace(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    Json(body): Json<Body>,
) -> Result<Json<Value>> {
    body.check()?;
    let client = app.db().await?;
    if body.name != name {
        return Err(Error::invalid("Rename a template with its own action."));
    }
    let made = client
        .query_opt(
            &format!(
                "UPDATE mail.templates t SET description = $2, subject = $3, preheader = $4, \
                    html = $5, \"text\" = $6, design = $7, draft = $8, status = $9, \
                    category = $10, tags = $11, folder = $12, favorite = $13, variables = $14, \
                    updated_at = now() WHERE name = $1 \
                    RETURNING {ROW}"
            ),
            &[
                &name,
                &body.description,
                &body.subject,
                &body.preheader,
                &body.html,
                &body.text,
                &body.design,
                &body.draft,
                &body.status,
                &body.category,
                &body.tags,
                &body.folder,
                &body.favorite,
                &body.variables,
            ],
        )
        .await?
        .ok_or_else(|| gone(&name))?;
    note(&client, &ctx, "updated", &name, json!({})).await?;
    Ok(Json(made.get(0)))
}

/// `DELETE /mail/v1/manage/mail-templates/{name}`: its versions go with it.
#[delete("/mail/v1/manage/mail-templates/{name}")]
pub async fn remove(app: Arc<App>, ctx: Admin, name: String) -> Result<Status> {
    let client = app.db().await?;
    if client.execute("DELETE FROM mail.templates WHERE name = $1", &[&name]).await? == 0 {
        return Err(gone(&name));
    }
    note(&client, &ctx, "deleted", &name, json!({})).await?;
    Ok(Status::NO_CONTENT)
}

/// `POST /mail/v1/manage/mail-templates/{name}/publish`: what waits in the draft becomes what is
/// sent, and a version to come back to.
///
/// Both happen in one transaction, so the newest version is always what is being sent.
#[post("/mail/v1/manage/mail-templates/{name}/publish")]
pub async fn publish(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    Maybe(body): Maybe<Publish>,
) -> Result<Json<Value>> {
    let words: String = body.map(|body| body.note).unwrap_or_default().chars().take(255).collect();
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let mut made: Value = tx
        .query_opt(
            &format!(
                "UPDATE mail.templates t SET subject = coalesce(draft->>'subject', subject), \
                    preheader = coalesce(draft->>'preheader', preheader), \
                    html = coalesce(draft->>'html', html), \"text\" = coalesce(draft->>'text', \
                    \"text\"), design = CASE WHEN draft ? 'design' THEN nullif(draft->'design', \
                    'null') ELSE design END, draft = NULL, status = 'published', \
                    published_at = now(), updated_at = now() \
                    WHERE name = $1 RETURNING {ROW}"
            ),
            &[&name],
        )
        .await?
        .ok_or_else(|| gone(&name))?
        .get(0);
    if made["html"] == "" && made["text"] == "" {
        return Err(Error::invalid("A template needs a body before it can be published."));
    }
    let number: i32 = tx
        .query_one(
            "INSERT INTO mail.versions (id, template, number, subject, preheader, html, \
                \"text\", design, note) SELECT $2, id, (SELECT coalesce(max(number), \
                0) + 1 FROM mail.versions v WHERE v.template = t.id), subject, preheader, \
                html, \"text\", design, $3 FROM mail.templates t \
                WHERE name = $1 RETURNING number",
            &[&name, &crate::engine::id(), &words],
        )
        .await?
        .get(0);
    note(&tx, &ctx, "published", &name, json!({"version": number})).await?;
    tx.commit().await?;
    made["version"] = number.into();
    Ok(Json(made))
}

/// `POST /mail/v1/manage/mail-templates/{name}/rename`.
#[post("/mail/v1/manage/mail-templates/{name}/rename")]
pub async fn rename(
    app: Arc<App>,
    ctx: Admin,
    Path(old): Path<String>,
    Json(body): Json<Rename>,
) -> Result<Json<Value>> {
    name(&body.to)?;
    let client = app.db().await?;
    if body.to == old {
        return Ok(Json(find(&client, &old).await?));
    }
    if client
        .query_opt("SELECT 1 FROM mail.templates WHERE name = $1", &[&body.to])
        .await?
        .is_some()
    {
        return Err(Error::conflict(format!(
            "There is a mail template called \"{}\" already.",
            body.to
        ))
        .code("already_exists"));
    }
    let made = client
        .query_opt(
            &format!(
                "UPDATE mail.templates t SET name = $2, updated_at = now() \
                    WHERE name = $1 RETURNING {ROW}"
            ),
            &[&old, &body.to],
        )
        .await?
        .ok_or_else(|| gone(&old))?;
    note(&client, &ctx, "renamed", &body.to, json!({"from": old})).await?;
    Ok(Json(made.get(0)))
}

/// `GET /mail/v1/manage/mail/templates/usage`: how often each template was sent, failed and was
/// last used.
#[get("/mail/v1/manage/mail/templates/usage")]
pub async fn usage(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    let data: Value = app
        .db()
        .await?
        .query_one(
            "SELECT coalesce(jsonb_object_agg(t.name, jsonb_build_object('sent', m.sent, \
                'failed', m.failed, 'last_30_days', m.lately, 'last_sent_at', m.last)), '{}') \
                FROM mail.templates t LEFT JOIN LATERAL (SELECT count(*) FILTER (WHERE status \
                IN ('sent', 'delivered', 'suppressed')) AS sent, \
                count(*) FILTER (WHERE status IN ('failed', 'bounced')) AS failed, \
                count(*) FILTER (WHERE created_at >= now() - interval '30 days') AS lately, \
                max(created_at) AS last FROM mail.messages WHERE template = t.name) m ON true",
            &[],
        )
        .await?
        .get(0);
    Ok(Json(json!({"data": data})))
}
