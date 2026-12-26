//! Mail's pages ask for the same things its own API has, under the same names.

use kernel::Result;
use serde_json::{Value, json};
use crate::{Answer, Asked, S, encode};

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    let mut path = format!("/mail/v1/manage/{}", p.iter().map(|part| encode(part)).collect::<Vec<_>>().join("/"));
    for (i, (name, value)) in q.iter().enumerate() { path += &format!("{}{}={}", if i == 0 { '?' } else { '&' }, encode(name), encode(value)); }
    let got = s.ask(method, &path, (method != "GET").then_some(body)).await?;
    Ok(if got.is_null() { json!({"ok": true}) } else { got }.into())
}
