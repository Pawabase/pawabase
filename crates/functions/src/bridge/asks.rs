//! `can`, `sql`, `cache`, `emit` and `queue`: what a function asks for beside the API.

use kernel::caller::policy_context;
use kernel::events::Events;
use kernel::policy::Cond;
use kernel::{App, Credential, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::bridge::turned_off;
use crate::queue::Ask;
use crate::state::{Call, Functions};
use crate::{names, queue};

/// The largest event, in bytes of JSON.
const LARGEST_EVENT: usize = 256 << 10;

/// A policy, and the record it is about.
#[derive(Deserialize)]
pub struct Question {
    policy: Value,
    record: Option<Value>,
}
/// Decided with the same policies the data API uses, about whoever called.
pub fn is_allowed(app: &App, call: &Call, asked: Question) -> Result<Value> {
    let mut context = policy_context(
        call.caller.as_ref(),
        &Credential::Function {
            name: call.function.clone(),
        },
        json!({"ip": call.ip}),
        &app.keys().values,
    );
    if let Some(record) = asked.record {
        context["input"] = record.clone();
        context["record"] = record;
    }
    Ok(json!({"allowed": Cond::read(&asked.policy)?.evaluate(&context, &app.catalog().policies)?}))
}

/// A statement and its values.
#[derive(Deserialize)]
pub struct Statement {
    text: String,
    #[serde(default)]
    params: Vec<Value>,
}
/// Runs a function's own SQL, when its settings allow it.
pub async fn run_sql(app: &App, call: &Call, asked: Statement) -> Result<Value> {
    if !call.sql {
        return Err(turned_off("sql"));
    }
    crate::sql::run(
        app,
        &asked.text,
        asked.params,
        &json!({"actor": call.actor(), "depth": call.depth + 1}).to_string(),
    )
    .await
}

/// One thing to do with the cache.
#[derive(Deserialize)]
#[serde(tag = "do", rename_all = "lowercase")]
pub enum CacheAsk {
    Get {
        key: String,
    },
    Delete {
        key: String,
    },
    Set {
        key: String,
        value: Value,
        ttl: Option<f64>,
    },
    Increment {
        key: String,
        by: Option<i64>,
        ttl: Option<f64>,
    },
}
/// Reads or changes the cache functions share.
pub fn use_cache(functions: &Functions, asked: CacheAsk) -> Result<Value> {
    let key = |key: String| {
        if key.is_empty() || key.len() > 500 {
            Err(Error::invalid(
                "A key in the cache has 1 to 500 characters.",
            ))
        } else {
            Ok(key)
        }
    };
    let seconds = |ttl: Option<f64>| ttl.map(|t| t.ceil().max(1.0) as u64);
    Ok(match asked {
        CacheAsk::Get { key } => functions.cache.get(&key),
        CacheAsk::Delete { key } => {
            functions.cache.delete(&key);
            Value::Null
        }
        CacheAsk::Set { key: k, value, ttl } => {
            functions.cache.set(key(k)?, value, seconds(ttl))?;
            Value::Null
        }
        CacheAsk::Increment { key: k, by, ttl } => {
            functions
                .cache
                .increment(key(k)?, by.unwrap_or(1), seconds(ttl))?
        }
    })
}

/// An event to send.
#[derive(Deserialize)]
pub struct Emit {
    r#type: String,
    #[serde(default)]
    data: Value,
}
/// Sends an event. Whatever it starts is one deeper, so a loop comes to an end.
pub async fn emit(app: &App, call: &Call, asked: Emit) -> Result<Value> {
    names::event(&asked.r#type)?;
    if asked.data.to_string().len() > LARGEST_EVENT {
        return Err(Error::invalid("An event holds at most 256 KB.").code("too_large"));
    }
    let id = Events::emit(
        &app.db().await?,
        &asked.r#type,
        &asked.data,
        Some(&call.actor()),
        call.depth + 1,
    )
    .await?;
    app.events.wake();
    Ok(json!({"id": id}))
}

/// A function to run later.
#[derive(Deserialize)]
pub struct Later {
    name: String,
    #[serde(default)]
    data: Value,
    #[serde(default)]
    delay: f64,
    retries: Option<i32>,
    key: Option<String>,
}
/// Puts a run of a function in the queue.
pub async fn put_off(app: &App, functions: &Functions, call: &Call, asked: Later) -> Result<Value> {
    functions.find(app, &asked.name).await?;
    functions.room(app).await?;
    let ask = Ask {
        delay: asked.delay,
        retries: asked.retries,
        key: asked.key,
        started_by: "queue",
        depth: call.depth,
    };
    queue::put(app, &asked.name, json!({"data": asked.data}), ask).await
}
