//! Live queries: a list from `/rest/v1`, read again when its table changes and sent when the answer is another one.
//!
//! The reading is a request to our own address as whoever asked, so what comes back is exactly what they could have read. People who ask the same thing
//! as the same person share one reading.

use std::{collections::HashMap, sync::{Arc, Mutex, atomic::{AtomicU64, Ordering}}, time::Duration};
use axum::{body::{Body, to_bytes}, http::Request};
use kernel::{App, Ctx, Error, Result, crypto::sha256};
use serde_json::{Map, Value, json};
use tokio::sync::{Notify, Semaphore};
use tower::ServiceExt;
use crate::{Realtime, changes, conn::Conn, held, who::Who};

const LARGEST: usize = 4 << 20;
const LONGEST: Duration = Duration::from_secs(20);
/// Readings at once, so that a busy table does not take every connection to the database.
const AT_ONCE: usize = 6;

/// What a live query reads.
#[derive(Clone, Debug, PartialEq)]
pub struct Asked { pub table: String, params: Vec<(String, String)>, limit: u64, offset: u64 }
impl Asked {
    /// The client's options, as `/rest/v1` takes them.
    pub fn read(table: &str, query: &Map<String, Value>) -> Result<Self> {
        let bad = |text: String| Error::invalid(text).code("bad_request");
        let text = |v: &Value| match v { Value::String(s) => s.clone(), other => other.to_string() };
        let number = |name: &str, or: u64, least: u64, most: u64| match query.get(name).filter(|v| !v.is_null()) {
            None => Ok(or),
            Some(v) => v.as_u64().or_else(|| v.as_str()?.parse().ok()).filter(|n| (least..=most).contains(n)).ok_or_else(|| bad(format!("{name} is a number from {least} to {most}."))),
        };
        let mut params = Vec::new();
        for (name, value) in query.iter().filter(|(_, v)| !v.is_null()) {
            match name.as_str() {
                "filter" => for (field, value) in value.as_object().ok_or_else(|| bad("filter is an object: field and value.".into()))? { params.push((format!("filter[{field}]"), text(value))); },
                "sort" | "select" | "q" => params.push((name.clone(), text(value))),
                "limit" | "offset" => {}
                other => return Err(bad(format!("A live query knows no \"{other}\": filter, sort, select, q, limit and offset."))),
            }
        }
        params.sort();
        Ok(Self { table: table.into(), params, limit: number("limit", 20, 1, 200)?, offset: number("offset", 0, 0, 1_000_000)? })
    }
    /// The pages that hold these rows: one when the offset starts a page, else two.
    fn pages(&self) -> std::ops::RangeInclusive<u64> { self.offset / self.limit + 1..=(self.offset + self.limit - 1) / self.limit + 1 }
    fn path(&self, page: u64) -> Result<String> {
        let mut url = reqwest::Url::parse("http://x/rest/v1").map_err(Error::internal)?;
        url.path_segments_mut().map_err(|()| Error::internal("a path"))?.push(&self.table);
        url.query_pairs_mut().extend_pairs(&self.params).append_pair("page", &page.to_string()).append_pair("per_page", &self.limit.to_string()).append_pair("count", "true");
        Ok(format!("{}?{}", url.path(), url.query().unwrap_or_default()))
    }
}

/// `last` is the sha256 of the answer it was last sent.
struct Holder { conn: Arc<Conn>, last: Option<String> }
/// Everyone who asked the same thing as the same person.
struct Group { asked: Asked, ctx: Ctx, holders: Mutex<HashMap<(String, String), Holder>>, changes: AtomicU64, wake: Notify }
impl Group {
    fn touch(&self) { self.changes.fetch_add(1, Ordering::AcqRel); self.wake.notify_one(); }
}
pub struct Live { groups: Mutex<HashMap<String, Arc<Group>>>, reading: Semaphore, pub sent: AtomicU64 }
impl Default for Live { fn default() -> Self { Self { groups: Mutex::default(), reading: Semaphore::new(AT_ONCE), sent: AtomicU64::new(0) } } }

fn same(asked: &Asked, who: &Who) -> String { json!([asked.table, asked.params, asked.limit, asked.offset, who.service(), who.ctx.caller, who.ctx.ip]).to_string() }
fn frame(id: &str, body: &str) -> String { format!("{{\"type\":\"query_result\",\"id\":{},{}", json!(id), &body[1..]) }

impl Live {
    pub fn len(&self) -> usize { held(&self.groups).values().map(|g| held(&g.holders).len()).sum() }
    pub fn changed(&self, table: &str) { for group in held(&self.groups).values().filter(|g| g.asked.table == table) { group.touch(); } }
    pub fn all_changed(&self) { for group in held(&self.groups).values() { group.touch(); } }

    /// Opens a live query, or puts another in the place of one with the same id. `opened` is called between its being allowed and its first answer.
    pub async fn open(rt: &Arc<Realtime>, conn: &Arc<Conn>, id: &str, asked: Asked, opened: impl FnOnce()) -> Result<()> {
        if id.is_empty() || id.len() > 64 { return Err(Error::invalid("A live query needs an id, 64 characters at most.").code("bad_request")); }
        let who = conn.who();
        changes::table(&rt.app.catalog(), &asked.table, &who)?;
        Self::close(rt, conn, id);
        if held(&conn.queries).len() >= rt.limits.queries { return Err(Error::forbidden(format!("One connection can hold {} live queries at most.", rt.limits.queries)).code("capacity")); }
        let (key, place) = (same(&asked, &who), (conn.id.clone(), id.to_owned()));
        held(&conn.queries).insert(id.to_owned(), asked.clone());
        let group = {
            let mut groups = held(&rt.live.groups);
            let group = groups.entry(key.clone()).or_insert_with(|| {
                let mut ctx = who.ctx.clone();
                (ctx.method, ctx.path) = ("GET".into(), format!("/rest/v1/{}", asked.table));
                let group = Arc::new(Group { asked, ctx, holders: Mutex::default(), changes: AtomicU64::new(0), wake: Notify::new() });
                tokio::spawn(Self::follow(rt.clone(), key.clone(), group.clone()));
                group
            });
            // here before the first reading, so that no change falls between
            held(&group.holders).insert(place.clone(), Holder { conn: conn.clone(), last: None });
            group.clone()
        };
        let before = group.changes.load(Ordering::Acquire);
        let body = match rt.live.evaluate(&rt.app, &group).await { Ok(body) => body, Err(error) => { Self::close(rt, conn, id); return Err(error); } };
        opened();
        conn.send(&frame(id, &body).into());
        if let Some(holder) = held(&group.holders).get_mut(&place) { holder.last = Some(sha256(&body)); }
        if group.changes.load(Ordering::Acquire) != before { group.wake.notify_one(); }
        if conn.closed.is_cancelled() { Self::close(rt, conn, id); }
        Ok(())
    }
    pub fn close(rt: &Realtime, conn: &Conn, id: &str) {
        if held(&conn.queries).remove(id).is_none() { return; }
        let place = (conn.id.clone(), id.to_owned());
        held(&rt.live.groups).retain(|_, group| {
            let mut holders = held(&group.holders);
            if holders.remove(&place).is_none() || !holders.is_empty() { return true; }
            group.wake.notify_one(); // its reader ends
            false
        });
    }
    pub fn close_all(rt: &Realtime, conn: &Conn) { let ids: Vec<String> = held(&conn.queries).keys().cloned().collect(); for id in ids { Self::close(rt, conn, &id); } }
    /// Someone else is on the connection now: what it holds is asked again as them.
    pub async fn ask_again(rt: &Arc<Realtime>, conn: &Arc<Conn>) {
        let all: Vec<(String, Asked)> = held(&conn.queries).iter().map(|(id, asked)| (id.clone(), asked.clone())).collect();
        for (id, asked) in all {
            if let Err(error) = Self::open(rt, conn, &id, asked, || ()).await { Self::close(rt, conn, &id); conn.say(json!({"type": "query_closed", "id": id, "reason": error.message})); }
        }
    }

    /// Reads a group's query again after each change, until nobody holds it.
    async fn follow(rt: Arc<Realtime>, key: String, group: Arc<Group>) {
        let mut failed = 0;
        loop {
            group.wake.notified().await;
            tokio::time::sleep(rt.limits.debounce).await;
            if held(&group.holders).is_empty() { return; }
            match rt.live.evaluate(&rt.app, &group).await {
                Ok(body) => {
                    failed = 0;
                    let hash = sha256(&body);
                    for ((_, id), holder) in held(&group.holders).iter_mut() {
                        // one without a last answer is waiting for its first
                        if holder.last.as_ref().is_none_or(|last| *last == hash) { continue; }
                        holder.conn.send(&frame(id, &body).into());
                        holder.last = Some(hash.clone());
                        rt.live.sent.fetch_add(1, Ordering::Relaxed);
                    }
                }
                Err(error) if error.status.is_client_error() && error.status.as_u16() != 429 => {
                    held(&rt.live.groups).retain(|k, g| k != &key || !Arc::ptr_eq(g, &group));
                    for ((_, id), holder) in held(&group.holders).drain() { held(&holder.conn.queries).remove(&id); holder.conn.say(json!({"type": "query_closed", "id": id, "reason": error.message})); }
                    return;
                }
                Err(_) => { tokio::time::sleep(Duration::from_secs([1, 2, 5, 10, 30][failed.min(4)])).await; failed += 1; group.wake.notify_one(); }
            }
        }
    }
    /// The rows and the count as the client takes them: `{"data": [...], "total": n}`.
    async fn evaluate(&self, app: &App, group: &Group) -> Result<String> {
        let _slot = self.reading.acquire().await.map_err(Error::internal)?;
        let asked = &group.asked;
        let (mut rows, mut total, mut first) = (Vec::new(), Value::Null, None);
        for page in asked.pages() {
            first.get_or_insert((page - 1) * asked.limit);
            let mut answer = tokio::time::timeout(LONGEST, Self::ask(app, group, asked.path(page)?)).await.map_err(|_| Error::unavailable("The query took too long."))??;
            let Some(Value::Array(some)) = answer.get_mut("data").map(Value::take) else { return Err(Error::unavailable("The data could not be read.")) };
            total = answer.get("total").cloned().unwrap_or_default();
            let last = some.len() < asked.limit as usize;
            rows.extend(some);
            if last { break; }
        }
        let skip = (asked.offset - first.unwrap_or_default()) as usize;
        Ok(json!({"data": rows.into_iter().skip(skip).take(asked.limit as usize).collect::<Vec<_>>(), "total": total}).to_string())
    }
    async fn ask(app: &App, group: &Group, path: String) -> Result<Value> {
        let router = app.router.get().ok_or_else(|| Error::unavailable("The data API is not ready yet."))?.clone();
        let mut request = Request::get(path).body(Body::empty()).map_err(Error::internal)?;
        request.extensions_mut().insert(group.ctx.clone());
        let Ok(response) = router.oneshot(request).await;
        let status = response.status();
        let body = to_bytes(response.into_body(), LARGEST).await.map_err(|_| Error::invalid("The answer is too large for a live query. Ask for fewer rows or fields.").code("bad_request"))?;
        let answer: Value = serde_json::from_slice(&body).unwrap_or_default();
        if status.is_success() { return Ok(answer); }
        let code = match status.as_u16() { 401 | 403 => "forbidden", 400..=499 => "bad_request", _ => "unavailable" };
        Err(Error::new(status, code, answer.get("message").and_then(Value::as_str).unwrap_or("The data could not be read.")))
    }
}
