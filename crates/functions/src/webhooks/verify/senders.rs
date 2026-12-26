//! How each service signs what it sends.

use axum::http::HeaderMap;
use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use hmac::Hmac;
use kernel::crypto::same;
use serde_json::json;
use sha1::Sha1;
use sha2::{Digest, Sha256, Sha512};

use crate::webhooks::signing::{hmac, signed};
use crate::webhooks::verify::reader::{Reader, WRONG, fits};
use crate::webhooks::verify::{Kind, Message, Options, contents};

/// Checks a message, and says what it is about.
///
/// Why it is refused is for the person who set it up; the sender only hears that it was.
pub fn check_message(
    kind: Kind,
    options: &Options,
    secret: &str,
    headers: &HeaderMap,
    body: &[u8],
    now: i64,
) -> Result<Message, String> {
    if kind != Kind::None && secret.is_empty() {
        return Err("There is no secret to check it with.".into());
    }
    let content_type = headers
        .get("content-type")
        .and_then(|value| value.to_str().ok())
        .map(str::trim)
        .unwrap_or_default();
    let message = Reader {
        headers,
        body,
        secret,
        now,
        data: contents(body, content_type),
    };
    let mut read = match kind {
        Kind::None => about(None, message.usual_kind()),
        Kind::Hmac => own_hmac(&message, options)?,
        Kind::Token => token(&message, options)?,
        Kind::Standard => standard(&message)?,
        Kind::Stripe => stripe(&message)?,
        Kind::Github => github(&message)?,
        Kind::Paystack => paystack(&message)?,
        Kind::Shopify => shopify(&message)?,
        Kind::Slack => slack(&message)?,
    };
    if read.id.is_none() && !options.id_header.is_empty() {
        read.id = message.said(&options.id_header).map(Into::into);
    }
    Ok(read)
}

/// A message that is accepted, with its id and its kind when it has them.
fn about(id: Option<String>, kind: Option<String>) -> Message {
    Message {
        id,
        kind: kind.unwrap_or_default(),
        answer: None,
    }
}

/// A sender we do not know, whose signature is described by the options.
fn own_hmac(message: &Reader, options: &Options) -> Result<Message, String> {
    let (key, body) = (message.secret.as_bytes(), message.body);
    let raw = match options.algorithm.as_str() {
        "sha512" => hmac::<Hmac<Sha512>>(key, &[body]),
        "sha1" => hmac::<Hmac<Sha1>>(key, &[body]),
        _ => message.sha256(&[body]),
    };
    let sent = message.need(&options.header)?;
    let sent = sent
        .strip_prefix(options.prefix.as_str())
        .ok_or_else(|| WRONG.to_owned())?;
    fits(if options.encoding == "base64" {
        same(sent, &B64.encode(raw))
    } else {
        same(&sent.to_ascii_lowercase(), &hex::encode(raw))
    })?;
    Ok(about(None, message.usual_kind()))
}

/// A sender that only sends the secret itself, in a header.
fn token(message: &Reader, options: &Options) -> Result<Message, String> {
    fits(same(message.need(&options.header)?, message.secret))?;
    Ok(about(None, message.usual_kind()))
}

/// Standard Webhooks, and Svix, which it comes from.
fn standard(message: &Reader) -> Result<Message, String> {
    let prefix = if message.headers.contains_key("svix-id") {
        "svix"
    } else {
        "webhook"
    };
    let id = message.need(&format!("{prefix}-id"))?;
    let at = message.recent(message.need(&format!("{prefix}-timestamp"))?)?;
    let wanted = signed(message.secret, id, at, message.body);
    fits(
        message
            .need(&format!("{prefix}-signature"))?
            .split_whitespace()
            .any(|one| same(one, &wanted)),
    )?;
    Ok(about(Some(id.into()), message.text("/type")))
}

/// Stripe: `t=…,v1=…`, over the time and the body.
fn stripe(message: &Reader) -> Result<Message, String> {
    let parts: Vec<_> = message
        .need("stripe-signature")?
        .split(',')
        .filter_map(|part| part.trim().split_once('='))
        .collect();
    let at = parts
        .iter()
        .find(|(name, _)| *name == "t")
        .map_or("", |(_, value)| *value);
    let wanted = hex::encode(message.sha256(&[at.as_bytes(), b".", message.body]));
    fits(
        parts
            .iter()
            .any(|(name, value)| *name == "v1" && same(value, &wanted)),
    )?;
    message.recent(at)?;
    Ok(about(message.text("/id"), message.text("/type")))
}

/// GitHub. Its event and what was done are put together: `issues.opened`.
fn github(message: &Reader) -> Result<Message, String> {
    let wanted = format!("sha256={}", hex::encode(message.sha256(&[message.body])));
    fits(same(message.need("x-hub-signature-256")?, &wanted))?;
    let action = message
        .text("/action")
        .map(|action| format!(".{action}"))
        .unwrap_or_default();
    Ok(about(
        message.said("x-github-delivery").map(Into::into),
        message
            .said("x-github-event")
            .map(|event| format!("{event}{action}")),
    ))
}

/// Paystack. It gives a message no id, and sends the very same one again: its body is its id.
fn paystack(message: &Reader) -> Result<Message, String> {
    let wanted = hex::encode(hmac::<Hmac<Sha512>>(
        message.secret.as_bytes(),
        &[message.body],
    ));
    fits(same(message.need("x-paystack-signature")?, &wanted))?;
    Ok(about(
        Some(hex::encode(Sha256::digest(message.body))),
        message.text("/event"),
    ))
}

/// Shopify.
fn shopify(message: &Reader) -> Result<Message, String> {
    fits(same(
        message.need("x-shopify-hmac-sha256")?,
        &B64.encode(message.sha256(&[message.body])),
    ))?;
    Ok(about(
        message.said("x-shopify-webhook-id").map(Into::into),
        message.said("x-shopify-topic").map(Into::into),
    ))
}

/// Slack. It first asks whether anybody is there, and wants its own word back.
fn slack(message: &Reader) -> Result<Message, String> {
    let at = message.need("x-slack-request-timestamp")?;
    let wanted = format!(
        "v0={}",
        hex::encode(message.sha256(&[b"v0:", at.as_bytes(), b":", message.body]))
    );
    fits(same(message.need("x-slack-signature")?, &wanted))?;
    message.recent(at)?;
    let kind = message.text("/type");
    let answer = (kind.as_deref() == Some("url_verification"))
        .then(|| json!({"challenge": message.data["challenge"]}));
    let kind = message
        .text("/event/type")
        .or(kind)
        .or_else(|| message.text("/command"));
    Ok(Message {
        answer,
        ..about(message.text("/event_id"), kind)
    })
}
