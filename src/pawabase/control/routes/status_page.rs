//! The public status page: `/status-page`, and the same as JSON at `/status-page.json`. It needs no
//! key and says only what its owner chose in Studio to show. Until they publish it, there is none.
//!
//! What it says comes from the requests the server counts anyway: how many failed of late, and how
//! many of each day of the last 90 succeeded.

use crate::engine::{App, Error, Json, Result};
use ax1s_db::{Executor, sql};
use ax1s_http::{HeaderValue, Html, IntoResponse, Response, get, header};
use serde_json::{Value, json};
use std::{fmt::Write, sync::Arc};

const DAYS: i64 = 90;
/// How long a browser may keep it, so that a busy page does not ask the database each time.
const KEPT: &str = "public, max-age=30";

/// What the counts call each part that Studio can name.
fn counted_as(source: &str) -> &'static str {
    match source {
        "data" => "tablo",
        "auth" => "idhub",
        "storage" => "storage_api",
        "realtime" => "realtime",
        "functions" => "functions",
        _ => "control",
    }
}

/// How a part is doing, from what was asked of it in the last minutes. A few failures of a quiet
/// part say little, so they do not count.
fn state(total: i64, failed: i64) -> &'static str {
    if total >= 5 && failed * 2 >= total {
        "outage"
    } else if total >= 20 && failed * 20 >= total {
        "degraded"
    } else {
        "operational"
    }
}

fn percent(total: i64, failed: i64) -> Option<f64> {
    (total > 0).then(|| ((total - failed) as f64 / total as f64 * 10_000.0).floor() / 100.0)
}

async fn read(app: &App) -> Result<Value> {
    let kept: Option<Value> = app
        .db
        .maybe_value(sql!("SELECT body FROM studio.kept WHERE kind = 'page' AND name = 'status'"))
        .await?;
    let Some(page) = kept.filter(|page| page["enabled"] == true) else {
        return Err(Error::not_found("There is nothing at this address."));
    };
    let days: Vec<Value> = app
        .db
        .values(sql!(
            "SELECT json_build_object('part', service, 'ago', current_date - bucket::date, \
                'total', sum(n), 'failed', coalesce(sum(n) FILTER (WHERE cls = 5), 0)) \
             FROM control.sums WHERE bucket >= current_date - 89 \
             GROUP BY service, current_date - bucket::date"
        ))
        .await?;
    let lately: Vec<Value> = app
        .db
        .values(sql!(
            "SELECT json_build_object('part', service, \
                'total', sum(n), 'failed', coalesce(sum(n) FILTER (WHERE cls = 5), 0)) \
             FROM control.sums WHERE bucket >= now() - interval '6 minutes' GROUP BY service"
        ))
        .await?;
    let number = |row: &Value, name: &str| row[name].as_i64().unwrap_or(0);

    let components: Vec<Value> = page["components"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|component| {
            let part = counted_as(component["source"].as_str().unwrap_or_default());
            let now = lately.iter().find(|row| row["part"] == part);
            let status = now.map_or("operational", |row| {
                state(number(row, "total"), number(row, "failed"))
            });
            let mine = || days.iter().filter(|row| row["part"] == part);
            let history: Vec<Option<f64>> = (0..DAYS)
                .rev()
                .map(|ago| {
                    let day = mine().find(|row| number(row, "ago") == ago)?;
                    percent(number(day, "total"), number(day, "failed"))
                })
                .collect();
            let total = mine().map(|row| number(row, "total")).sum();
            let failed = mine().map(|row| number(row, "failed")).sum();
            json!({
                "name": component["name"], "description": component["description"],
                "status": status, "uptime": percent(total, failed), "days": history,
            })
        })
        .collect();
    let worst = ["outage", "degraded"]
        .into_iter()
        .find(|bad| components.iter().any(|c| c["status"] == *bad))
        .unwrap_or("operational");
    Ok(json!({
        "title": page["title"], "description": page["description"],
        "contact_url": page["contact_url"], "status": worst, "components": components,
    }))
}

/// Text put in the page, so that nothing in it is read as HTML.
fn safe(value: &Value) -> String {
    let mut out = String::new();
    for c in value.as_str().unwrap_or_default().chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            c => out.push(c),
        }
    }
    out
}

const STYLE: &str = "\
:root{color-scheme:light dark;--bg:#fafafa;--card:#fff;--line:#e6e6e8;--fg:#141416;--dim:#6b6b73;--up:#22a06b;--slow:#d9a016;--down:#d93a3a;--none:#d8d8dc}\
@media(prefers-color-scheme:dark){:root{--bg:#08090a;--card:#101113;--line:#222327;--fg:#f4f4f5;--dim:#8b8b93;--none:#2a2b30}}\
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,sans-serif}\
main{max-width:680px;margin:0 auto;padding:48px 20px}\
h1{font-size:24px;margin:0}p{margin:4px 0 0;color:var(--dim)}a{color:inherit}\
.all{margin:28px 0;padding:14px 18px;border-radius:12px;border:1px solid var(--line);background:var(--card);font-weight:600}\
.card{padding:18px;border:1px solid var(--line);border-top:0;background:var(--card)}\
.card:first-of-type{border-top:1px solid var(--line);border-radius:12px 12px 0 0}.card:last-of-type{border-radius:0 0 12px 12px}\
.row{display:flex;justify-content:space-between;gap:12px}.row b{font-weight:600}\
.bars{display:flex;gap:2px;height:28px;margin-top:12px}.bars i{flex:1;border-radius:2px;background:var(--none)}\
.bars i.operational{background:var(--up)}.bars i.degraded{background:var(--slow)}.bars i.outage{background:var(--down)}\
.operational{color:var(--up)}.degraded{color:var(--slow)}.outage{color:var(--down)}\
footer{display:flex;justify-content:space-between;margin-top:16px;font-size:13px;color:var(--dim)}";

fn page(shown: &Value) -> String {
    let title = safe(&shown["title"]);
    let headline = match shown["status"].as_str() {
        Some("outage") => "Some services are down",
        Some("degraded") => "Some services are having trouble",
        _ => "All services are working",
    };
    let mut html = format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" \
         content=\"width=device-width,initial-scale=1\"><meta http-equiv=\"refresh\" content=\"60\">\
         <title>{title}</title><style>{STYLE}</style></head><body><main><h1>{title}</h1><p>{}</p>\
         <div class=\"all {}\">{headline}</div>",
        safe(&shown["description"]),
        shown["status"].as_str().unwrap_or("operational"),
    );
    for component in shown["components"].as_array().into_iter().flatten() {
        let status = component["status"].as_str().unwrap_or("operational");
        let uptime = component["uptime"]
            .as_f64()
            .map_or_else(|| "No traffic yet".to_owned(), |up| format!("{up}% of requests succeeded"));
        let _ = write!(
            html,
            "<section class=\"card\"><div class=\"row\"><b>{}</b><span class=\"{status}\">{status}</span></div>\
             <p>{}</p><div class=\"bars\">",
            safe(&component["name"]),
            safe(&component["description"]),
        );
        for day in component["days"].as_array().into_iter().flatten() {
            let kind = match day.as_f64() {
                None => "",
                Some(up) if up >= 99.0 => "operational",
                Some(up) if up >= 90.0 => "degraded",
                Some(_) => "outage",
            };
            let _ = write!(html, "<i class=\"{kind}\"></i>");
        }
        let _ = write!(html, "</div><p>Last {DAYS} days · {uptime}</p></section>");
    }
    let contact = shown["contact_url"].as_str().unwrap_or_default();
    // Only an address a browser opens as a page or a letter: never a script.
    let help = if ["https://", "http://", "mailto:"].iter().any(|start| contact.starts_with(start)) {
        format!("<a href=\"{}\" rel=\"noreferrer\">Get help</a>", safe(&shown["contact_url"]))
    } else {
        String::new()
    };
    let _ = write!(
        html,
        "<footer><span>{help}</span><a href=\"/status-page.json\">JSON</a></footer></main></body></html>"
    );
    html
}

fn kept_a_while(mut response: Response) -> Response {
    let headers = response.headers_mut();
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static(KEPT));
    headers.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static("default-src 'none'; style-src 'unsafe-inline'"),
    );
    response
}

/// `GET /status-page`
#[get("/status-page")]
pub async fn show(app: Arc<App>) -> Result<Response> {
    Ok(kept_a_while(Html(page(&read(&app).await?)).into_response()))
}

/// `GET /status-page.json`
#[get("/status-page.json")]
pub async fn data(app: Arc<App>) -> Result<Response> {
    Ok(kept_a_while(Json(read(&app).await?).into_response()))
}
