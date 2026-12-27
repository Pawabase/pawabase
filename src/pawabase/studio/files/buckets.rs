//! Buckets: what may be in one, and who may reach it.

use crate::engine::Result;
use ax1s_db::{Record, sql};
use serde_json::{Map, Value, json};

use crate::studio::answer::{Answer, done};
use crate::studio::client::Studio;
use crate::studio::request::{Asked, asked, encode};

/// Where the storage part keeps them.
pub const BUCKETS: &str = "/storage/v1/manage/buckets";

/// Studio's name for each policy of a bucket, and the storage part's.
const POLICIES: [(&str, &str); 5] = [
    ("read_policy", "read"),
    ("write_policy", "write"),
    ("update_policy", "update"),
    ("delete_policy", "delete"),
    ("list_policy", "list"),
];

/// A bucket in Studio's words. A largest size of 0 is no limit of its own.
fn shown(b: &Value) -> Value {
    let mut out = json!({
        "id": b["name"],
        "name": b["name"],
        "description": b["description"],
        "public": b["public"],
        "accepts": b["types"],
        "max_bytes": b["max_size"].as_i64().unwrap_or(0),
        "signed_uploads": true,
        "signed_downloads": false,
        "transforms": b["pictures"],
        "cache_max_age": b["cache_seconds"],
        "created_at": b["created_at"],
        "updated_at": b["updated_at"]
    });
    for (theirs, ours) in POLICIES {
        out[theirs] = b["policies"][ours].clone();
    }
    out
}

/// What a page sent, in the storage part's words. A field it left out is left out here too, so it is not changed.
fn sent(b: &Value) -> Value {
    let mut out = Map::new();
    for (theirs, ours) in [
        ("name", "name"),
        ("description", "description"),
        ("public", "public"),
        ("accepts", "types"),
        ("cache_max_age", "cache_seconds"),
        ("transforms", "pictures"),
    ] {
        if let Some(v) = b.get(theirs).filter(|v| !v.is_null()) {
            out.insert(ours.into(), v.clone());
        }
    }
    // 0 is no limit of its own: the server's applies
    if let Some(most) = b.get("max_bytes") {
        out.insert(
            "max_size".into(),
            most.as_i64().filter(|n| *n > 0).map_or(Value::Null, Value::from),
        );
    }
    let policies: Map<String, Value> = POLICIES
        .iter()
        .filter_map(|(theirs, ours)| Some(((*ours).to_owned(), b.get(*theirs)?.clone())))
        .collect();
    out.insert("policies".into(), policies.into());
    out.into()
}

/// A bucket's address in the storage part, with `rest` behind its name.
pub fn bucket(name: &str, rest: &str) -> String {
    format!("{BUCKETS}/{}{rest}", encode(name))
}

/// Every bucket.
pub async fn list(studio: &Studio) -> Result<Answer> {
    Ok(json!({"data": studio.all(BUCKETS).await?.iter().map(shown).collect::<Vec<_>>()}).into())
}

/// Makes one.
pub async fn create(studio: &Studio, body: Value) -> Result<Answer> {
    Ok(Answer::With(
        http::StatusCode::CREATED,
        shown(&studio.ask("POST", BUCKETS, Some(sent(&body))).await?),
    ))
}

/// One bucket.
pub async fn one(studio: &Studio, name: &str) -> Result<Answer> {
    Ok(shown(&studio.get(&bucket(name, "")).await?).into())
}

/// Changes a bucket, or makes it when there is none with that name: the page saves both the same way.
pub async fn save(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    let there = studio
        .db()
        .maybe::<Record>(sql!("SELECT 1 FROM files.buckets WHERE name = {name}"))
        .await?
        .is_some();
    let mut wish = sent(&body);
    if there {
        return Ok(shown(&studio.ask("PATCH", &bucket(name, ""), Some(wish)).await?).into());
    }
    wish["name"] = name.into();
    Ok(shown(&studio.ask("POST", BUCKETS, Some(wish)).await?).into())
}

/// Deletes a bucket. With files in it that is refused, unless the page says that they go too.
pub async fn remove(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    let with = if asked(query, "files").is_some() || asked(query, "force").is_some() {
        "?files=delete"
    } else {
        ""
    };
    studio.ask("DELETE", &bucket(name, with), None).await?;
    done()
}
