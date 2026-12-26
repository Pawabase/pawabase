//! What Studio and secret keys manage: channel rules, and what is going on now.

use std::sync::Arc;
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use kernel::{Admin, App, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{Realtime, rules::{KEEP, KEEP_SECONDS, MOST_KEPT, Rule, check_pattern, forget_uses}};

#[derive(Deserialize)] pub struct Page { #[serde(default)] q: String, page: Option<i64>, per_page: Option<i64> }
impl Page { fn at(&self) -> (i64, i64) { (self.page.unwrap_or(1).clamp(1, 1_000_000), self.per_page.unwrap_or(50).clamp(1, 200)) } }

const COLUMNS: &str = "jsonb_build_object('pattern', pattern, 'subscribe', subscribe, 'publish', publish, 'presence', presence, 'history', history, 'keep', keep, 'keep_seconds', keep_seconds, 'description', description, 'most', most, 'rate', rate, 'max_bytes', max_bytes, 'created_at', created_at, 'updated_at', updated_at)";

pub async fn rules(State(app): State<Arc<App>>, _: Admin, Query(query): Query<Page>) -> Result<Json<Value>> {
    let (page, per_page) = query.at();
    let client = app.db().await?;
    let sql = format!("SELECT {COLUMNS}, count(*) OVER () FROM realtime.channels WHERE strpos(pattern, $1) > 0 ORDER BY pattern LIMIT $2 OFFSET $3");
    let rows = client.query(&sql, &[&query.q, &per_page, &((page - 1) * per_page)]).await?;
    let total: i64 = rows.first().map_or(0, |r| r.get(1));
    Ok(Json(json!({"data": rows.iter().map(|r| r.get::<_, Value>(0)).collect::<Vec<_>>(), "page": page, "per_page": per_page, "total": total})))
}
/// `null` for `presence` and `history` follows `subscribe`; `false` is nobody but servers.
#[derive(Deserialize)] #[serde(deny_unknown_fields)]
pub struct Given { #[serde(rename = "pattern")] _pattern: Option<String>, subscribe: Value, #[serde(default)] publish: Option<Value>, presence: Option<Value>, history: Option<Value>, keep: Option<i32>, keep_seconds: Option<i32>, #[serde(default)] description: String, #[serde(default)] most: i32, #[serde(default)] rate: i32, #[serde(default)] max_bytes: i32 }
pub async fn put_rule(rt: Arc<Realtime>, State(app): State<Arc<App>>, admin: Admin, Path(pattern): Path<String>, Json(given): Json<Given>) -> Result<Json<Value>> {
    check_pattern(&pattern)?;
    let (keep, keep_seconds) = (given.keep.unwrap_or(KEEP), given.keep_seconds.unwrap_or(KEEP_SECONDS));
    if !(0..=MOST_KEPT).contains(&keep) { return Err(Error::invalid(format!("A channel keeps from 0 to {MOST_KEPT} messages."))); }
    if !(60..=30 * 86_400).contains(&keep_seconds) { return Err(Error::invalid("Messages are kept from a minute to 30 days.")); }
    if [given.most, given.rate, given.max_bytes].iter().any(|n| *n < 0) { return Err(Error::invalid("A limit is a number, or 0 for none.")); }
    if given.description.len() > 500 { return Err(Error::invalid("The description is too long.")); }
    let rule = Rule::new(pattern, given.subscribe, given.publish.unwrap_or(json!(false)), given.presence, given.history, keep, keep_seconds, given.description)?.limits(given.most, given.rate, given.max_bytes);
    rule.check(&app)?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let sql = format!("INSERT INTO realtime.channels (pattern, subscribe, publish, presence, history, keep, keep_seconds, description, most, rate, max_bytes) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        ON CONFLICT (pattern) DO UPDATE SET subscribe = excluded.subscribe, publish = excluded.publish, presence = excluded.presence, history = excluded.history, keep = excluded.keep, keep_seconds = excluded.keep_seconds,
          description = excluded.description, most = excluded.most, rate = excluded.rate, max_bytes = excluded.max_bytes, updated_at = now() RETURNING {COLUMNS}");
    let row = tx.query_one(&sql, &[&rule.pattern, &rule.subscribe, &rule.publish, &rule.presence, &rule.history, &rule.keep, &rule.keep_seconds, &rule.description, &rule.most, &rule.rate, &rule.max_bytes]).await?;
    rule.write_uses(&tx).await?;
    audit(&tx, &admin, "realtime.rule.saved", &rule.pattern, json!({"subscribe": rule.subscribe, "publish": rule.publish})).await?;
    tx.commit().await?;
    drop(client);
    rt.read_rules().await?;
    Ok(Json(row.get(0)))
}
pub async fn delete_rule(rt: Arc<Realtime>, State(app): State<Arc<App>>, admin: Admin, Path(pattern): Path<String>) -> Result<StatusCode> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    if tx.execute("DELETE FROM realtime.channels WHERE pattern = $1", &[&pattern]).await? == 0 { return Err(Error::not_found("There is no rule for this pattern.")); }
    forget_uses(&tx, &pattern).await?;
    audit(&tx, &admin, "realtime.rule.deleted", &pattern, json!({})).await?;
    tx.commit().await?;
    drop(client);
    rt.read_rules().await?;
    Ok(StatusCode::NO_CONTENT)
}
pub async fn stats(rt: Arc<Realtime>, _: Admin) -> Json<Value> {
    let mut stats = rt.hub.stats();
    stats["live_queries"] = json!(rt.live.len());
    stats["live_updates"] = json!(rt.live.sent.load(std::sync::atomic::Ordering::Relaxed));
    Json(stats)
}
/// Channels someone is on now, the busiest first.
pub async fn active(rt: Arc<Realtime>, _: Admin, Query(query): Query<Page>) -> Json<Value> {
    let (page, per_page) = query.at();
    let mut busy: Vec<_> = rt.hub.busy().into_iter().filter(|(name, ..)| name.contains(&query.q)).collect();
    busy.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let data: Vec<Value> = busy.iter().skip(((page - 1) * per_page) as usize).take(per_page as usize).map(|(channel, on, present)| json!({"channel": channel, "subscribers": on, "present": present})).collect();
    Json(json!({"data": data, "page": page, "per_page": per_page, "total": busy.len()}))
}
