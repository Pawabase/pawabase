//! The values functions find in `env`. Only their names are ever read back.

use kernel::Result;
use serde_json::{Map, Value, json};

use crate::answer::{Answer, done};
use crate::client::Studio;
use crate::request::encode;

/// The names, and when each was last set.
pub async fn list(studio: &Studio) -> Result<Answer> {
    Ok(json!({
        "data": studio
            .rows(
                "SELECT jsonb_build_object('name', name, 'updated_at', \
                 updated_at) FROM fn.env ORDER BY name",
                &[],
            )
            .await?
    })
    .into())
}

/// Sets one; the others stay as they are.
pub async fn set(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    studio
        .ask(
            "PUT",
            "/functions/v1/manage/values",
            Some(Value::Object(Map::from_iter([(
                name.to_owned(),
                body["value"].as_str().unwrap_or_default().into(),
            )]))),
        )
        .await?;
    done()
}

/// Deletes one.
pub async fn remove(studio: &Studio, name: &str) -> Result<Answer> {
    studio
        .ask(
            "DELETE",
            &format!("/functions/v1/manage/values/{}", encode(name)),
            None,
        )
        .await?;
    done()
}
