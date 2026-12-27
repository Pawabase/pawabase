//! What the project holds now, for its plan. What is counted as it happens is in
//! [`crate::engine::allowance`].

use crate::engine::{
    App, Error, Result,
    allowance::{METERS, Meter},
};
use ax1s_db::sql;
use chrono::{NaiveDate, Utc};
use serde_json::{Value, json};

/// Writes down what was counted. Often, so that little is lost when the program ends badly.
pub async fn count(app: &App) -> Result<()> {
    app.allowance.write_down(&app.db).await
}

/// Looks up how much the project holds. Files a second name was given to are there once.
pub async fn measure(app: &App) -> Result<()> {
    let db = &app.db;
    let files = sql!(
        "SELECT coalesce(sum(size), 0)::bigint
        FROM (SELECT max(size) AS size FROM files.objects GROUP BY blob) f"
    );
    let people = sql!(
        "SELECT count(*) FROM auth.active
        WHERE month = date_trunc('month', now() AT TIME ZONE 'UTC')::date"
    );
    app.allowance.set(Meter::Files, db.value(files).await?);
    app.allowance.set(Meter::Users, db.value(people).await?);
    let database = sql!("SELECT pg_database_size(current_database())::bigint");
    app.allowance.set(Meter::Database, db.value(database).await?);
    Ok(())
}

/// How each amount is called, its group, its unit, and whether it starts again every month.
fn words(meter: Meter) -> (&'static str, &'static str, &'static str, bool) {
    match meter {
        Meter::Requests => ("Requests", "Traffic", "count", true),
        Meter::Traffic => ("Traffic", "Traffic", "bytes", true),
        Meter::Messages => ("Realtime messages", "Traffic", "count", true),
        Meter::Users => ("Active users", "People", "count", true),
        Meter::Files => ("Files", "Data", "bytes", false),
        Meter::Database => ("Database", "Data", "bytes", false),
    }
}

/// What a month that is over came to: Cloud asks for it once more when the next has begun.
async fn earlier(app: &App, month: &str) -> Result<Value> {
    let day = NaiveDate::parse_from_str(&format!("{month}-01"), "%Y-%m-%d")
        .map_err(|_| Error::invalid("A month is YYYY-MM."))?;
    let mut rows = Vec::new();
    for meter in METERS {
        let key = meter.key();
        let used: i64 = match meter {
            Meter::Files | Meter::Database => app.allowance.used(meter),
            Meter::Users => {
                let people = sql!("SELECT count(*) FROM auth.active WHERE month = {day}");
                app.db.value(people).await?
            }
            _ => {
                let kept = sql!(
                    "SELECT coalesce(sum(n), 0)::bigint FROM pb.usage
                    WHERE month = {day} AND meter = {key}"
                );
                app.db.value(kept).await?
            }
        };
        rows.push(json!({"limit": meter.limit(), "used": used}));
    }
    Ok(json!({"month": month, "data": rows}))
}

/// What was used of each part of the plan, as Studio and Cloud read it. Measured now, unless it is
/// for an earlier month.
pub async fn usage(app: &App, month: Option<&str>) -> Result<Value> {
    count(app).await?;
    measure(app).await?;
    if let Some(month) = month.filter(|month| *month != Utc::now().format("%Y-%m").to_string()) {
        return earlier(app, month).await;
    }
    let rows: Vec<Value> = METERS
        .into_iter()
        .map(|meter| {
            let (label, group, unit, monthly) = words(meter);
            let (used, most) = (app.allowance.used(meter), app.allowance.most(meter.limit()));
            let percent = most.map(|most| (used as f64 / most as f64 * 1000.0).round() / 10.0);
            json!({
                "limit": meter.limit(), "label": label, "group": group, "unit": unit,
                "used": used, "allowed": most.unwrap_or(0), "percent": percent,
                "period": monthly.then_some("month"),
            })
        })
        .collect();
    let plan = app.allowance.plan();
    Ok(json!({"plan": Some(&plan.name).filter(|name| !name.is_empty()), "data": rows}))
}
