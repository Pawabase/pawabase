//! Topics for a page that only listens: `Sse::new(live.subscribe(["prices"]).await?)`.

use crate::Update;
use ax1s_core::{Error, Result};
use ax1s_http::{Event, IntoEvent};

impl IntoEvent for Update {
    /// The same JSON as over a socket.
    fn into_event(self) -> Result<Event, Error> {
        Ok(match self {
            Self::Message(message) => {
                Event::text(String::from_utf8_lossy(message.wire())).id(message.place())
            }
            Self::Missed(topic) => {
                Event::json(&serde_json::json!({ "topic": &*topic, "missed": true }))
            }
        })
    }
}
