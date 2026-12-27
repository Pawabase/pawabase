//! `/realtime/v1/manage/stats` and `/active`: numbers since the start, and the busiest channels.

use std::sync::Arc;

use crate::engine::Admin;
use crate::engine::Json;
use ax1s_http::{Query, get, routes};
use serde_json::{Value, json};

use crate::realtime::{routes::manage::rules::RuleListQuery, state::Realtime};

/// `GET …/stats`: what this server did since it started.
#[get("/realtime/v1/manage/stats")]
pub async fn stats(realtime: Arc<Realtime>, _: Admin) -> Json<Value> {
    let mut stats = realtime.hub.stats();
    stats["live_queries"] = json!(realtime.live.len());
    stats["live_updates"] = json!(realtime.live.sent.load(std::sync::atomic::Ordering::Relaxed));
    Json(stats)
}

/// `GET …/active`: channels someone is on now, the busiest first.
#[get("/realtime/v1/manage/active")]
pub async fn active(
    realtime: Arc<Realtime>,
    _: Admin,
    Query(query): Query<RuleListQuery>,
) -> Json<Value> {
    let (page, per_page) = query.at();
    let mut busy: Vec<_> =
        realtime.hub.busy().into_iter().filter(|(name, ..)| name.contains(&query.q)).collect();
    busy.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let data: Vec<Value> = busy
        .iter()
        .skip(((page - 1) * per_page) as usize)
        .take(per_page as usize)
        .map(|(channel, on, present)| {
            json!({
                "channel": channel,
                "subscribers": on,
                "present": present,
            })
        })
        .collect();
    Json(json!({"data": data, "page": page, "per_page": per_page, "total": busy.len()}))
}
