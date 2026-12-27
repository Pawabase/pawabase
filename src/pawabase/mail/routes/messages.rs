//! Sending, and the log of what was sent.
//!
//! `POST /mail/v1/send` is for the project's own servers: it queues and answers at once. The
//! addresses under `manage` are for Studio, where a person waits to see how it went.

use crate::engine::Json;
use ax1s_http::{Query, Status, get, post, routes};
use std::sync::Arc;

use crate::engine::{Admin, App, Error, Result, app::audit};
use chrono::Utc;
use serde_json::{Value, json};

use crate::mail::{
    messages::{Body, Message, ROW, at_once, compose, gone, queue},
    provider::Parcel,
    routes::query::Asked,
    state::Mail,
};

/// `POST /mail/v1/send`: queues a message, and answers 201 with its id and status before it is
/// sent.
#[post("/mail/v1/send")]
pub async fn send(
    app: Arc<App>,
    _: Admin,
    Json(body): Json<Body>,
) -> Result<(Status, Json<Value>)> {
    let (at, source) = (body.scheduled_at, body.source.clone().unwrap_or_else(|| "api".into()));
    let message = compose(&app, body, &source).await?;
    let status = queue(&app, &message, at).await?;
    Ok((Status::CREATED, Json(json!({"id": message.parcel.id, "status": status}))))
}

/// Sends while the caller waits.
#[post("/mail/v1/manage/mail/send")]
pub async fn now(
    app: Arc<App>,
    mail: Arc<Mail>,
    _: Admin,
    Json(body): Json<Body>,
) -> Result<Json<Value>> {
    send_now(&app, &mail, body, "composer").await
}

/// The same to try a provider.
#[post("/mail/v1/manage/mail/test")]
pub async fn test(
    app: Arc<App>,
    mail: Arc<Mail>,
    _: Admin,
    Json(body): Json<Body>,
) -> Result<Json<Value>> {
    send_now(&app, &mail, body, "studio").await
}

/// Without any content a message gets a short one of ours, so a provider can be tried with nothing
/// but an address.
async fn send_now(app: &App, mail: &Mail, mut body: Body, source: &str) -> Result<Json<Value>> {
    let at = body.scheduled_at;
    if body.subject.is_none()
        && body.template.is_none()
        && body.text.is_none()
        && body.html.is_none()
    {
        body.subject = Some("A test from Pawabase".into());
        body.text = Some("Email works. This was sent from Studio.".into());
    }
    let message = compose(app, body, source).await?;
    if let Some(at) = at.filter(|at| *at > Utc::now()) {
        queue(app, &message, Some(at)).await?;
        return Ok(Json(json!({
            "id": message.parcel.id,
            "scheduled": true,
            "scheduled_at": at,
            "to": message.parcel.to,
        })));
    }
    Ok(Json(at_once(app, mail, &message).await?))
}

/// `GET /mail/v1/manage/mail/log`: newest first, filtered by status, template, source, age and
/// text.
///
/// One row more than asked for is read, which tells whether there is a next page without counting
/// the whole table.
#[get("/mail/v1/manage/mail/log")]
pub async fn list(app: Arc<App>, _: Admin, Query(query): Asked) -> Result<Json<Value>> {
    let word = |name: &str| query.get(name).map(|v| v.trim()).filter(|v| !v.is_empty());
    let n = |name: &str, or: i64, low: i64, high: i64| {
        word(name).and_then(|v| v.parse::<i64>().ok()).unwrap_or(or).clamp(low, high)
    };
    let (limit, offset) = (n("limit", 100, 1, 500), n("offset", 0, 0, 1_000_000));
    let statuses: Option<Vec<String>> =
        word("status").filter(|s| *s != "all").map(|s| s.split(',').map(str::to_owned).collect());
    let like = word("q").map(|query| {
        format!("%{}%", query.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_"))
    });
    let minutes = word("minutes").map(|_| n("minutes", 1440, 5, 90 * 1440) as i32);
    let mut rows: Vec<Value> = app
        .db()
        .await?
        .query(
            &format!(
                "SELECT {ROW} FROM mail.messages \
                    WHERE ($1::text[] IS NULL OR status = ANY($1)) \
                    AND ($2::text IS NULL OR template = $2) \
                    AND ($3::text IS NULL OR source = $3) \
                    AND ($4::int IS NULL OR created_at >= now() - make_interval(mins => $4)) \
                    AND ($5::text IS NULL OR subject ILIKE $5 OR array_to_string(\"to\", \
                    ' ') ILIKE $5) ORDER BY id DESC \
                    LIMIT $6 OFFSET $7"
            ),
            &[
                &statuses,
                &word("template"),
                &word("source"),
                &minutes,
                &like,
                &(limit + 1),
                &offset,
            ],
        )
        .await?
        .iter()
        .map(|row| row.get(0))
        .collect();
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    Ok(Json(json!({"data": rows, "more": more})))
}

/// `GET /mail/v1/manage/mail/log/{id}`: one message with its contents and every later try at it.
#[get("/mail/v1/manage/mail/log/{id}")]
pub async fn one(app: Arc<App>, _: Admin, id: String) -> Result<Json<Value>> {
    let client = app.db().await?;
    let mut row: Value = client
        .query_opt(
            &format!(
                "SELECT {ROW} || jsonb_build_object('html', html, 'text', \"text\", 'data', \
                    data) FROM mail.messages WHERE id = $1"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(gone)?
        .get(0);
    row["retries"] = client
        .query(&format!("SELECT {ROW} FROM mail.messages WHERE retry_of = $1 ORDER BY id"), &[&id])
        .await?
        .iter()
        .map(|row| row.get::<_, Value>(0))
        .collect();
    Ok(Json(row))
}

/// `POST /mail/v1/manage/mail/log/{id}/retry`: sends a copy, linked to the original.
///
/// Refused for sign-in mail, whose contents are not kept.
#[post("/mail/v1/manage/mail/log/{id}/retry")]
pub async fn again(app: Arc<App>, mail: Arc<Mail>, ctx: Admin, id: String) -> Result<Json<Value>> {
    let row = app
        .db()
        .await?
        .query_opt(
            "SELECT \"to\", subject, html, \"text\", from_email, reply_to, coalesce(cc, \
                '{}'), coalesce(bcc, '{}'), coalesce(attachments, '[]'), template, source, \
                data FROM mail.messages WHERE id = $1",
            &[&id],
        )
        .await?
        .ok_or_else(gone)?;
    let message = Message {
        parcel: Parcel {
            id: crate::engine::id(),
            to: row.get(0),
            subject: row.get(1),
            html: row.get(2),
            text: row.get(3),
            from: row.get(4),
            reply_to: row.get(5),
            cc: row.get(6),
            bcc: row.get(7),
            attachments: serde_json::from_value(row.get(8)).map_err(Error::internal)?,
        },
        template: row.get(9),
        source: row.get(10),
        data: row.get(11),
        retry_of: Some(id.clone()),
    };
    if message.parcel.html.is_none() && message.parcel.text.is_none() {
        return Err(Error::conflict(
            "What a sign-in email said is not kept, because it holds a link or a code. \
                The person can ask for another one.",
        ));
    }
    let mut sent = at_once(&app, &mail, &message).await?;
    audit(&app.db().await?, &ctx, "mail.sent_again", &id, json!({})).await?;
    sent["template"] = json!(message.template);
    Ok(Json(sent))
}

/// `POST /mail/v1/manage/mail/log/{id}/cancel`: only what has not left yet.
#[post("/mail/v1/manage/mail/log/{id}/cancel")]
pub async fn cancel(app: Arc<App>, ctx: Admin, id: String) -> Result<Json<Value>> {
    let client = app.db().await?;
    if client
        .execute(
            "UPDATE mail.messages SET status = 'canceled', updated_at = now() \
                WHERE id = $1 AND status IN ('scheduled', 'queued')",
            &[&id],
        )
        .await?
        == 0
    {
        return Err(Error::conflict("Only a message still waiting to be sent can be cancelled."));
    }
    audit(&client, &ctx, "mail.cancelled", &id, json!({})).await?;
    Ok(Json(json!({"canceled": true})))
}
