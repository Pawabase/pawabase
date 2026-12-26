//! One try: signing a message, sending it, and reading what came back.

use std::collections::BTreeMap;
use std::time::Duration;

use chrono::{DateTime, Utc};
use kernel::{App, net};
use tokio_postgres::Row;

use crate::webhooks::signing::signed;

/// How long a receiver has to answer.
const TIME: Duration = Duration::from_secs(15);

/// The longest a receiver may ask to be left alone, in seconds.
const LONGEST: i64 = 24 * 3600;

/// Of an answer, this much is kept.
const KEPT: usize = 4000;

/// What one try came to.
#[derive(Default)]
pub struct Tried {
    pub status: Option<i32>,
    pub error: Option<String>,
    pub answer: String,
    pub wait: Option<u64>,
}
/// Sends messages. Its client refuses addresses inside our own network.
pub struct Send(reqwest::Client);

impl Send {
    /// Makes the client every delivery is sent with.
    pub fn new(app: &App) -> Self {
        Self(net::public_client(
            app.settings.functions.private_network,
            TIME,
        ))
    }

    /// Sends `body` once.
    pub async fn attempt(&self, app: &App, endpoint: &Row, id: &str, body: String) -> Tried {
        let fail = |error: String| Tried {
            error: Some(error),
            ..Default::default()
        };
        let to = match net::check(endpoint.get("url"), app.settings.functions.private_network) {
            Ok(to) => to,
            Err(error) => return fail(error.message),
        };
        let Some(secrets) = secrets(app, endpoint) else {
            return fail("Its secret could not be read. Make a new one.".into());
        };
        let at = Utc::now().timestamp();
        let signature = secrets
            .iter()
            .map(|secret| signed(secret, id, at, body.as_bytes()))
            .collect::<Vec<_>>()
            .join(" ");
        let mut request = self.0.post(to);
        for (name, value) in own_headers(app, endpoint) {
            request = request.header(name, value);
        }
        let sent = request
            .header("content-type", "application/json")
            .header("user-agent", "Pawabase-Webhooks/1")
            .header("webhook-id", id)
            .header("webhook-timestamp", at)
            .header("webhook-signature", signature)
            .body(body)
            .send()
            .await;
        let mut reply = match sent {
            Ok(reply) => reply,
            Err(error) if error.is_timeout() => {
                return fail(format!(
                    "It did not answer within {} seconds.",
                    TIME.as_secs()
                ));
            }
            Err(error) if error.is_connect() => return fail("It could not be reached.".into()),
            Err(_) => return fail("The connection broke off.".into()),
        };
        let status = reply.status();
        let wait = reply
            .headers()
            .get("retry-after")
            .and_then(|value| value.to_str().ok())
            .and_then(retry_after);
        let mut raw = Vec::new();
        while raw.len() < KEPT {
            match reply.chunk().await {
                Ok(Some(part)) => raw.extend_from_slice(&part[..part.len().min(KEPT - raw.len())]),
                _ => break,
            }
        }
        let answer = String::from_utf8_lossy(&raw).replace('\0', "");
        let error = match status.as_u16() {
            200..=299 => None,
            410 => Some("It answered 410: it wants no more messages.".into()),
            other => Some(format!("It answered {other}.")),
        };
        Tried {
            status: Some(status.as_u16().into()),
            error,
            answer,
            wait,
        }
    }
}

/// The secrets that sign: the one of now and, for a day after it was changed, the one before.
fn secrets(app: &App, endpoint: &Row) -> Option<Vec<String>> {
    let old: Option<Vec<u8>> = endpoint
        .get::<_, Option<DateTime<Utc>>>("old_until")
        .filter(|until| *until > Utc::now())
        .and_then(|_| endpoint.get("old_sealed"));
    let mut secrets = Vec::new();
    for sealed in std::iter::once(endpoint.get::<_, Vec<u8>>("sealed")).chain(old) {
        match app.seal.open("webhook", &sealed) {
            Ok(secret) => secrets.push(String::from_utf8_lossy(&secret).into_owned()),
            Err(error) => {
                tracing::error!(%error, "a webhook's secret cannot be read");
                return None;
            }
        }
    }
    Some(secrets)
}

/// The headers someone added, which are sealed in the database.
fn own_headers(app: &App, endpoint: &Row) -> BTreeMap<String, String> {
    match endpoint.get::<_, Option<Vec<u8>>>("headers") {
        Some(sealed) => app
            .seal
            .open("webhook headers", &sealed)
            .ok()
            .and_then(|h| serde_json::from_slice(&h).ok())
            .unwrap_or_default(),
        None => Default::default(),
    }
}

/// How long a receiver asks to be left alone, in seconds: a number, or a time.
fn retry_after(text: &str) -> Option<u64> {
    let seconds = text.trim().parse::<i64>().ok().or_else(|| {
        Some((DateTime::parse_from_rfc2822(text).ok()?.to_utc() - Utc::now()).num_seconds())
    })?;
    (seconds > 0).then(|| seconds.min(LONGEST) as u64)
}
