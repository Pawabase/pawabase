//! Whether a message really is from who it says, by the signature its sender puts on it, and what
//! the message is about.
//!
//! Every check is over the bytes as they came. One that has a time in it is refused when that is
//! more than five minutes off, so a message somebody caught cannot be sent again later.

mod options;
mod reader;
mod senders;

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub use options::Options;
pub use senders::check_message;

/// Who signs, and so how.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    None,
    Standard,
    Stripe,
    Github,
    Paystack,
    Shopify,
    Slack,
    Hmac,
    Token,
}
/// What a message that was accepted is about.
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
        return reqwest::Url::parse(&format!("http://x/?{text}"))
            .map(|url| {
                Value::Object(
                    url.query_pairs()
                        .map(|(k, v)| (k.into_owned(), v.into_owned().into()))
                        .collect(),
                )
            })
            .unwrap_or(Value::Null);
    }
    serde_json::from_slice(body).unwrap_or_else(|_| String::from_utf8_lossy(body).into())
}
