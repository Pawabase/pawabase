//! Sendly: mail over one HTTP call instead of SMTP.

use std::time::Duration;

use kernel::post::Refusal;
use serde_json::{Value, json};

use super::parcel::{Parcel, Taken};

/// Where Sendly answers.
const API: &str = "https://api.sendlyai.com";

/// A Sendly account, by its key.
pub struct Sendly {
    pub http: reqwest::Client,
    pub key: String,
}

impl Sendly {
    /// Live and test keys start differently; a test key sends to nobody.
    pub fn mode(&self) -> &'static str {
        if self.key.starts_with("sk_live_") {
            "live"
        } else if self.key.starts_with("sk_test_") {
            "test"
        } else {
            "unknown"
        }
    }

    /// One request with the key, limited to 15 seconds. An answer that is not JSON counts as an
    /// empty one.
    async fn ask(
        &self,
        request: reqwest::RequestBuilder,
    ) -> std::result::Result<(u16, Value), String> {
        let answer = request
            .bearer_auth(&self.key)
            .timeout(Duration::from_secs(15))
            .send()
            .await
            .map_err(|_| "Sendly could not be reached.".to_owned())?;
        Ok((
            answer.status().as_u16(),
            answer.json().await.unwrap_or(Value::Null),
        ))
    }

    /// Sends a parcel. The message id goes along as the idempotency key, so a try after a lost
    /// answer does not send a second copy.
    ///
    /// Link tracking is turned off: it would rewrite links that hold one-time tokens.
    pub async fn send(
        &self,
        parcel: &Parcel,
        sender: &str,
        reply_to: Option<&str>,
    ) -> std::result::Result<Taken, Refusal> {
        // the links in our mails are left as they are written
        let mut body = json!({
            "channel": "email",
            "to": parcel.to,
            "subject": parcel.subject,
            "tracking": false,
            "from": sender,
        });
        for (name, value) in [("html", &parcel.html), ("text", &parcel.text)] {
            if let Some(v) = value.as_ref().filter(|v| !v.is_empty()) {
                body[name] = json!(v);
            }
        }
        if let Some(to) = reply_to {
            body["replyTo"] = json!(to);
        }
        for (name, list) in [("cc", &parcel.cc), ("bcc", &parcel.bcc)] {
            if !list.is_empty() {
                body[name] = json!(list);
            }
        }
        if !parcel.attachments.is_empty() {
            body["attachments"] = parcel
                .attachments
                .iter()
                .map(|f| {
                    json!({
                        "filename": f.filename,
                        "content": f.content,
                        "contentType": f.content_type,
                    })
                })
                .collect();
        }
        // the same message sent twice goes out once
        let (status, said) = self
            .ask(
                self.http
                    .post(format!("{API}/v1/messages"))
                    .header("Idempotency-Key", &parcel.id)
                    .json(&body),
            )
            .await
            .map_err(|e| (e, true))?;
        if !(200..300).contains(&status) {
            let words = match &said["message"] {
                Value::String(s) => s.clone(),
                Value::Array(all) => all
                    .iter()
                    .filter_map(Value::as_str)
                    .collect::<Vec<_>>()
                    .join("; "),
                _ => format!("Sendly answered {status}."),
            };
            return Err((
                explained(status, said["code"].as_str().unwrap_or_default())
                    .map_or(words, str::to_owned),
                status == 429 || status >= 500,
            ));
        }
        let (accepted, skipped) = (
            said["accepted"].as_i64().unwrap_or(parcel.to.len() as i64),
            said["skipped"].as_i64().unwrap_or(0),
        );
        Ok(Taken {
            id: said["id"].as_str().map(str::to_owned),
            sent: accepted > 0 || skipped == 0,
            said: json!({
                "provider": "sendly",
                "status": said["status"],
                "accepted": accepted,
                "skipped": skipped,
                "suppressed": accepted == 0 && skipped > 0,
                "rejected": said["rejected"],
            }),
        })
    }

    /// Whether a key works, by listing the sending domains. A key that may only send is refused
    /// that list, which still proves the key.
    pub async fn check(&self) -> Value {
        if self.key.is_empty() {
            return json!({"ok": false, "error": "No Sendly key is set."});
        }
        if self.mode() == "unknown" {
            return json!({
                "ok": false,
                "error": "A Sendly key starts with sk_live_ or sk_test_.",
            });
        }
        match self.ask(self.http.get(format!("{API}/v1/domains"))).await {
            Err(error) => json!({"ok": false, "error": error}),
            Ok((403, _)) => {
                json!({
                    "ok": true,
                    "mode": self.mode(),
                    "domains": [],
                    "note": "This key can send but cannot list your sending domains.",
                })
            }
            Ok((status, _)) if status >= 400 => {
                json!({
                    "ok": false,
                    "error": explained(status, "")
                        .map_or_else(|| format!("Sendly answered {status}."), str::to_owned),
                })
            }
            Ok((_, said)) => {
                let rows = said["data"]
                    .as_array()
                    .or(said.as_array())
                    .cloned()
                    .unwrap_or_default();
                let domains: Vec<Value> = rows
                    .iter()
                    .filter(|row| row.is_object())
                    .map(|row| {
                        let status = row["status"].as_str().unwrap_or_default().to_lowercase();
                        json!({
                            "domain": row["domain"].as_str().or(row["name"].as_str()),
                            "verified": row["verified"] == true
                                || ["verified", "active", "ready"].contains(&status.as_str()),
                        })
                    })
                    .collect();
                json!({"ok": true, "mode": self.mode(), "domains": domains})
            }
        }
    }
}

/// What a refusal means for the person who set this up. Sendly's own words are used for everything
/// not listed.
fn explained(status: u16, code: &str) -> Option<&'static str> {
    Some(match (status, code) {
        (_, "credits_exhausted") | (402, _) => {
            "Sendly has no credit left for this kind of message. Buy credit in the Sendly \
                dashboard and try again."
        }
        (401, _) => {
            "Sendly did not accept the API key. Check that it is copied in full and has \
                not been revoked."
        }
        (403, _) => "This Sendly key is not allowed to do that. It needs the messages:send scope.",
        (429, _) => "Sendly's sending limit for this account was reached.",
        _ => return None,
    })
}
