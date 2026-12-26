//! Whether a message really is from who it says, by the signature its sender puts on it, and what the message is about.
//!
//! Every check is over the bytes as they came. One that has a time in it is refused when that is more than five minutes off, so a message somebody caught
//! cannot be sent again later.

use axum::http::HeaderMap;
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use hmac::Hmac;
use kernel::crypto::same;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256, Sha512};
use super::signing::{hmac, signed};

const LATE: i64 = 300;
const WRONG: &str = "Its signature does not fit the secret.";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind { None, Standard, Stripe, Github, Paystack, Shopify, Slack }

#[derive(Debug, Default)]
pub struct Message {
    /// The sender's own id of it, to notice one that comes twice.
    pub id: Option<String>,
    pub kind: String,
    /// What to answer, for senders that first ask whether anybody is there.
    pub answer: Option<Value>,
}

/// The body as data: JSON, a form, or else its text.
pub fn contents(body: &[u8], content_type: &str) -> Value {
    if content_type.contains("x-www-form-urlencoded") {
        let text = String::from_utf8_lossy(body);
        return reqwest::Url::parse(&format!("http://x/?{text}")).map(|url| Value::Object(url.query_pairs().map(|(k, v)| (k.into_owned(), v.into_owned().into())).collect())).unwrap_or(Value::Null);
    }
    serde_json::from_slice(body).unwrap_or_else(|_| String::from_utf8_lossy(body).into())
}

/// Why it is refused is for the person who set it up; the sender only hears that it was.
pub fn check(kind: Kind, secret: &str, headers: &HeaderMap, body: &[u8], now: i64) -> Result<Message, String> {
    let said = |name: &str| headers.get(name).and_then(|v| v.to_str().ok()).map(str::trim).filter(|v| !v.is_empty());
    let need = |name: &str| said(name).ok_or_else(|| format!("It came without the {name} header."));
    let recent = |text: &str| match text.parse::<i64>() { Err(_) => Err("Its time is not a number.".to_owned()), Ok(at) if now.saturating_sub(at).saturating_abs() > LATE => Err("It was signed more than five minutes ago.".to_owned()), Ok(at) => Ok(at) };
    let fits = |yes: bool| if yes { Ok(()) } else { Err(WRONG.to_owned()) };
    let sha256 = |parts: &[&[u8]]| hmac::<Hmac<Sha256>>(secret.as_bytes(), parts);
    if kind != Kind::None && secret.is_empty() { return Err("There is no secret to check it with.".into()); }
    let data = contents(body, said("content-type").unwrap_or_default());
    let text = |path: &str| data.pointer(path).and_then(Value::as_str).map(str::to_owned);
    let message = |id: Option<String>, kind: Option<String>| Message { id, kind: kind.unwrap_or_default(), answer: None };
    Ok(match kind {
        Kind::None => message(None, text("/type").or_else(|| text("/event"))),
        Kind::Standard => {
            let prefix = if headers.contains_key("svix-id") { "svix" } else { "webhook" };
            let id = need(&format!("{prefix}-id"))?;
            let at = recent(need(&format!("{prefix}-timestamp"))?)?;
            let wanted = signed(secret, id, at, body);
            fits(need(&format!("{prefix}-signature"))?.split_whitespace().any(|one| same(one, &wanted)))?;
            message(Some(id.into()), text("/type"))
        }
        Kind::Stripe => {
            let parts: Vec<_> = need("stripe-signature")?.split(',').filter_map(|part| part.trim().split_once('=')).collect();
            let at = parts.iter().find(|(name, _)| *name == "t").map_or("", |(_, value)| *value);
            let wanted = hex::encode(sha256(&[at.as_bytes(), b".", body]));
            fits(parts.iter().any(|(name, value)| *name == "v1" && same(value, &wanted)))?;
            recent(at)?;
            message(text("/id"), text("/type"))
        }
        Kind::Github => {
            fits(same(need("x-hub-signature-256")?, &format!("sha256={}", hex::encode(sha256(&[body])))))?;
            let action = text("/action").map(|a| format!(".{a}")).unwrap_or_default();
            message(said("x-github-delivery").map(Into::into), said("x-github-event").map(|event| format!("{event}{action}")))
        }
        Kind::Paystack => {
            fits(same(need("x-paystack-signature")?, &hex::encode(hmac::<Hmac<Sha512>>(secret.as_bytes(), &[body]))))?;
            // it gives a message no id, and sends the very same one again
            message(Some(hex::encode(Sha256::digest(body))), text("/event"))
        }
        Kind::Shopify => {
            fits(same(need("x-shopify-hmac-sha256")?, &B64.encode(sha256(&[body]))))?;
            message(said("x-shopify-webhook-id").map(Into::into), said("x-shopify-topic").map(Into::into))
        }
        Kind::Slack => {
            let at = need("x-slack-request-timestamp")?;
            fits(same(need("x-slack-signature")?, &format!("v0={}", hex::encode(sha256(&[b"v0:", at.as_bytes(), b":", body])))))?;
            recent(at)?;
            let kind = text("/type");
            let answer = (kind.as_deref() == Some("url_verification")).then(|| json!({"challenge": data["challenge"]}));
            Message { answer, ..message(text("/event_id"), text("/event/type").or(kind).or_else(|| text("/command"))) }
        }
    })
}
