//! What happens on the channels at this moment: connections, who listens where, and sending a message by hand.

use kernel::Result;
use serde_json::{Value, json};

use crate::answer::{Answer, done, nothing};
use crate::client::Studio;
use crate::realtime::rules::shown;
use crate::request::{Asked, encode, number, text};

/// `/studio/api/realtime/…`. The answers are the realtime part's own, with the few names changed that the pages have for them.
pub async fn live(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    let at = |rest: &str| format!("/realtime/v1/manage/{rest}");
    match (method, parts) {
        ("GET", ["summary"]) => {
            let mut now = studio.get(&at("stats")).await?;
            now["published"] = now["messages"].take();
            now["denied"] = now["refused"].clone();
            now["live_query_updates"] = now["live_updates"].take();
            now["counters"] = json!({
                "published": now["published"],
                "delivered": now["delivered"],
                "live_query_updates": now["live_query_updates"],
                "dropped": now["dropped"],
                "denied": now["denied"],
                "failed": 0
            });
            Ok(now.into())
        }
        ("GET", ["connections"]) => Ok(studio.get(&at("connections")).await?.into()),
        ("DELETE", ["connections", id]) => {
            studio
                .ask("DELETE", &at(&format!("connections/{}", encode(id))), None)
                .await?;
            done()
        }
        ("GET", ["channels"]) => Ok(studio.get(&at("live")).await?.into()),
        ("GET", ["channels", name]) => {
            let mut found = studio
                .get(&at(&format!(
                    "live/{}?limit={}",
                    encode(name),
                    number(query, "limit", 100, 1, 1000)
                )))
                .await?;
            let configured = found["rule"]["configured"].clone();
            found["rule"] = shown(
                &found["rule"],
                studio
                    .kept_one("channel", text(&found["rule"], "pattern"))
                    .await?
                    .as_ref(),
            );
            found["rule"]["configured"] = configured;
            Ok(found.into())
        }
        ("DELETE", ["channels", name, "subscribers"]) => {
            studio
                .ask(
                    "DELETE",
                    &at(&format!("live/{}/subscribers", encode(name))),
                    None,
                )
                .await?;
            done()
        }
        ("DELETE", ["channels", name, "subscribers", id]) => {
            studio
                .ask(
                    "DELETE",
                    &at(&format!("live/{}/subscribers/{}", encode(name), encode(id))),
                    None,
                )
                .await?;
            done()
        }
        ("GET", ["activity"]) => Ok(studio.get(&at("activity")).await?.into()),
        ("POST", ["publish"]) => Ok(studio
            .ask("POST", "/realtime/v1/publish", Some(body))
            .await?
            .into()),
        _ => Err(nothing()),
    }
}
