//! Mail's pages ask for the same things the mail part's own API has, under the same names, so every question is passed on as it is.

use kernel::Result;
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::request::{Asked, encode};

/// `/studio/api/platform/mail…`: the same path and query under `/mail/v1/manage/`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    let mut path = format!(
        "/mail/v1/manage/{}",
        parts
            .iter()
            .map(|part| encode(part))
            .collect::<Vec<_>>()
            .join("/")
    );
    for (i, (name, value)) in query.iter().enumerate() {
        path += &format!(
            "{}{}={}",
            if i == 0 { '?' } else { '&' },
            encode(name),
            encode(value)
        );
    }
    let got = studio
        .ask(method, &path, (method != "GET").then_some(body))
        .await?;
    Ok(if got.is_null() {
        json!({"ok": true})
    } else {
        got
    }
    .into())
}
