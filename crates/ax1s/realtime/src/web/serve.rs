//! Lets a page choose its topics itself, with the client in `js/realtime.js`.

use super::Socket;
use crate::{Live, Member, Place};
use ax1s_core::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json, value::RawValue};
use std::time::Instant;

/// A page asks for something.
#[derive(Debug, Clone)]
pub struct Ask {
    /// Where.
    pub topic: String,
    /// What.
    pub action: Action,
    /// Who, if [`Socket::introduce`] said so.
    pub member: Option<String>,
}

/// What a page can ask for.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    /// To get what is published to a topic.
    Subscribe,
    /// To publish to a topic.
    Publish,
    /// To see who is in a topic, and be seen there.
    Members,
}

/// An answer to an [`Ask`]: `true`, `false`, or a `Result` of one or of nothing.
pub trait Verdict {
    /// An error is told to the page.
    fn verdict(self) -> Result;
}

impl Verdict for bool {
    fn verdict(self) -> Result {
        match self {
            true => Ok(()),
            false => Err(Error::forbidden("This is not allowed.")),
        }
    }
}

impl Verdict for () {
    fn verdict(self) -> Result {
        Ok(())
    }
}

impl<T: Verdict> Verdict for Result<T> {
    fn verdict(self) -> Result {
        self.and_then(Verdict::verdict)
    }
}

/// Lets everyone do everything. For trying things out.
pub async fn everyone(_: Ask) -> bool {
    true
}

/// The client for a page, to serve as a file: `get("/realtime.js", async || …)`.
pub const CLIENT: &str = include_str!("../../js/realtime.js");

/// One socket may have this many topics.
const MOST: usize = 200;

#[derive(Deserialize)]
struct Says<'a> {
    subscribe: Option<String>,
    unsubscribe: Option<String>,
    publish: Option<String>,
    after: Option<String>,
    #[serde(default)]
    members: bool,
    name: Option<String>,
    #[serde(borrow)]
    data: Option<&'a RawValue>,
    /// Given back with the answer, so that a page knows which one it is.
    r#ref: Option<Value>,
}

impl Socket {
    /// Says who this is, for [`serve`](Self::serve): others see them in topics they enter, and what
    /// they publish says that it is from them.
    pub fn introduce(&mut self, id: &str, info: &impl serde::Serialize) -> Result {
        self.inner().me = Some(Member::new(id, info)?);
        Ok(())
    }

    /// Lets the page subscribe and publish itself, to as many topics as it likes over this one
    /// socket. You only say what is allowed.
    ///
    /// ```
    /// use ax1s_realtime::{Action, Ask, Live, Result, Socket, ws};
    ///
    /// #[ws("/live")]
    /// async fn live(mut socket: Socket, live: Live) -> Result {
    ///     socket.serve(&live, async |ask: Ask| match ask.action {
    ///         Action::Subscribe => ask.topic.starts_with("news:"),
    ///         _ => false,
    ///     })
    ///     .await
    /// }
    /// ```
    ///
    /// The page uses [`CLIENT`], which connects again by itself and gets what it missed.
    pub async fn serve<V: Verdict>(
        &mut self,
        live: &Live,
        allow: impl AsyncFn(Ask) -> V,
    ) -> Result {
        self.inner().wrapped = true;
        let mut budget = Budget::new();
        while let Some(frame) = self.next().await {
            let says: Says = match serde_json::from_slice(frame.bytes()) {
                Ok(says) => says,
                Err(error) => {
                    self.json(&json!({ "error": "invalid", "message": error.to_string() })).await?;
                    continue;
                }
            };
            let topic = says.subscribe.as_ref().or(says.unsubscribe.as_ref());
            let topic = topic.or(says.publish.as_ref()).cloned().unwrap_or_default();
            let done = match budget.take() {
                true => self.act(live, &allow, &says, &topic).await,
                false => Err(Error::too_many("This is too much at once.")),
            };
            let mut answer = match done {
                Ok(Some(answer)) => answer,
                // Nobody waits for it, and it went well.
                Ok(None) if says.r#ref.is_none() => continue,
                Ok(None) => json!({ "topic": topic, "done": true }),
                Err(error) => {
                    if error.status() >= 500 {
                        tracing::error!("{error:?}");
                    }
                    let mut body = serde_json::to_value(error.body())?;
                    body["topic"] = topic.into();
                    body
                }
            };
            if let Some(reference) = says.r#ref {
                answer["ref"] = reference;
            }
            self.json(&answer).await?;
        }
        Ok(())
    }

    async fn act<V: Verdict>(
        &mut self,
        live: &Live,
        allow: &impl AsyncFn(Ask) -> V,
        says: &Says<'_>,
        topic: &str,
    ) -> Result<Option<Value>> {
        let me = self.inner().me.clone();
        let member = me.as_ref().map(|me| me.id.clone());
        let ask = |action| {
            let ask = Ask { topic: topic.into(), action, member: member.clone() };
            async move { allow(ask).await.verdict() }
        };
        if says.unsubscribe.is_some() {
            self.unsubscribe(topic);
            return Ok(None);
        }
        if says.publish.is_some() {
            ask(Action::Publish).await?;
            let mut message = live.publish(topic, says.data.unwrap_or(RawValue::NULL));
            if let Some(name) = &says.name {
                message = message.name(name);
            }
            if let Some(member) = &member {
                message = message.from(member);
            }
            message.await?;
            return Ok(None);
        }
        if says.subscribe.is_none() {
            let text = "Say `subscribe`, `unsubscribe` or `publish`, with the name of a topic.";
            return Err(Error::invalid(text));
        }
        ask(Action::Subscribe).await?;
        if says.members {
            ask(Action::Members).await?;
        }
        if self.inner().topics(live)?.len() >= MOST {
            return Err(Error::too_many("These are too many topics for one socket."));
        }
        // An id from who knows where is as good as one that is not kept any more.
        let last = says.after.as_ref().map(|id| id.parse().unwrap_or(Place { era: 0, number: 0 }));
        let topics = self.inner().topics(live)?;
        let place = match last {
            Some(last) => topics.join_after(topic, last).await?,
            None => topics.join(topic).await?,
        };
        let mut answer = json!({ "topic": topic, "subscribed": true, "id": place.to_string() });
        if says.members {
            self.watch(live, topic).await?;
            if let Some(me) = &me
                && !self.inner().stays(topic)
            {
                let stay = live.enter_as(topic, me).await?;
                self.inner().stay(topic, stay);
            }
            answer["members"] = serde_json::to_value(live.members(topic).await?)?;
        }
        Ok(Some(answer))
    }
}

/// Fifty things a second, and two hundred at once: enough for a page that opens, not for a flood.
struct Budget {
    left: f64,
    since: Instant,
}

impl Budget {
    fn new() -> Self {
        Self { left: 200.0, since: Instant::now() }
    }

    fn take(&mut self) -> bool {
        let now = Instant::now();
        let more = now.duration_since(self.since).as_secs_f64() * 50.0;
        (self.left, self.since) = ((self.left + more).min(200.0), now);
        let enough = self.left >= 1.0;
        self.left -= f64::from(u8::from(enough));
        enough
    }
}
