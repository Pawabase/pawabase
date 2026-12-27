//! Who is in a topic.

use crate::{
    Live, check_name, check_topic, members_key,
    message::{Draft, Kind},
};
use ax1s_core::{Error, Result};
use parking_lot::Mutex;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{json, value::RawValue};
use std::{
    collections::{BTreeMap, HashMap},
    sync::Arc,
    time::Duration,
};

/// Someone who is in a topic.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Member {
    /// Who it is. The same person in two tabs is one member.
    pub id: String,
    /// What was said about them, in JSON.
    pub info: Box<RawValue>,
}

impl Member {
    pub(crate) fn new(id: &str, info: &impl Serialize) -> Result<Self> {
        check_name(id)?;
        let info = serde_json::value::to_raw_value(info)?;
        if info.get().len() > 4096 {
            return Err(Error::too_large("What is said about a member has to fit in 4 KB."));
        }
        Ok(Self { id: id.into(), info })
    }

    /// What was said about them.
    pub fn info<T: DeserializeOwned>(&self) -> Result<T> {
        Ok(serde_json::from_str(self.info.get())?)
    }
}

/// By topic, then by id: what was said, and how often they are here.
type Here = HashMap<Arc<str>, BTreeMap<String, (Box<RawValue>, usize)>>;

#[derive(Default)]
pub(crate) struct Members(Mutex<Here>);

/// How long someone may be away before others hear of it. A page that is loaded anew is not news.
const GRACE: Duration = Duration::from_secs(3);

impl Members {
    pub fn of(&self, channel: &str) -> Vec<Member> {
        let here = self.0.lock();
        let members = here.get(channel).into_iter().flatten();
        members.map(|(id, (info, _))| Member { id: id.clone(), info: info.clone() }).collect()
    }

    #[cfg(feature = "redis")]
    pub fn channels(&self) -> Vec<Arc<str>> {
        self.0.lock().keys().cloned().collect()
    }

    /// `then` runs while others wait, so that news comes in the order it happened.
    fn come(&self, channel: &Arc<str>, member: &Member, then: impl FnOnce()) {
        let mut here = self.0.lock();
        let members = here.entry(channel.clone()).or_default();
        let known = members.entry(member.id.clone()).or_insert((member.info.clone(), 0));
        known.0 = member.info.clone();
        known.1 += 1;
        if known.1 == 1 {
            then();
        }
    }

    fn go(&self, channel: &str, id: &str, then: impl FnOnce()) {
        let mut here = self.0.lock();
        let Some(members) = here.get_mut(channel) else { return };
        let Some((_, times)) = members.get_mut(id) else { return };
        *times -= 1;
        if *times == 0 {
            members.remove(id);
            if members.is_empty() {
                here.remove(channel);
            }
            then();
        }
    }
}

/// Someone's stay in a topic. When it is dropped they leave, three seconds later, so that nobody
/// sees them go and come when they load a page anew.
#[must_use = "they leave when this is dropped"]
pub struct Presence {
    live: Live,
    channel: Arc<str>,
    id: String,
}

impl Live {
    /// Lets others see that someone is in a topic. It says nothing about who may listen.
    ///
    /// ```
    /// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
    /// # let live = ax1s_realtime::Live::memory();
    /// let stay = live.enter("room:1", "ada", &"Ada Lovelace").await?;
    ///
    /// assert_eq!(live.members("room:1").await?[0].id, "ada");
    /// # drop(stay);
    /// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
    /// ```
    pub async fn enter(&self, channel: &str, id: &str, info: &impl Serialize) -> Result<Presence> {
        self.enter_as(channel, &Member::new(id, info)?).await
    }

    pub(crate) async fn enter_as(&self, channel: &str, member: &Member) -> Result<Presence> {
        check_topic(channel)?;
        let channel: Arc<str> = channel.into();
        let mut told = None;
        self.hub.members.come(&channel, member, || {
            told = Some(self.tell_members(&channel, Kind::Joined, member))
        });
        // From here on it is undone when this is dropped, also when Redis cannot be reached.
        let presence = Presence { live: self.clone(), channel, id: member.id.clone() };
        if let Some(told) = told {
            told?.done().await?;
        }
        Ok(presence)
    }

    /// Who is in a topic, on all servers.
    pub async fn members(&self, channel: &str) -> Result<Vec<Member>> {
        check_topic(channel)?;
        #[cfg(feature = "redis")]
        if let Some(redis) = &self.hub.redis {
            return redis.members(channel).await;
        }
        Ok(self.hub.members.of(channel))
    }

    fn tell_members(&self, channel: &Arc<str>, kind: Kind, member: &Member) -> Result<Told> {
        let draft = match kind {
            Kind::Left => Draft::new(channel, kind, &json!({ "id": member.id }))?,
            _ => Draft::new(channel, kind, member)?,
        };
        #[cfg(feature = "redis")]
        if let Some(redis) = &self.hub.redis {
            let news = redis.tell_members(channel.clone(), kind, member.clone(), draft.body());
            return Ok(Told(Some(news)));
        }
        let key = members_key(channel);
        // Without listeners nobody has to know: who comes later gets the whole list.
        if self.hub.find(&key).is_some() {
            self.publish_here(&key, draft);
        }
        Ok(Told::default())
    }
}

/// News that may still be on its way to Redis.
#[derive(Default)]
struct Told(#[cfg(feature = "redis")] Option<tokio::sync::oneshot::Receiver<Result>>);

impl Told {
    #[allow(clippy::unused_async)]
    async fn done(self) -> Result {
        #[cfg(feature = "redis")]
        if let Some(answer) = self.0 {
            return answer.await.unwrap_or_else(|_| {
                Err(Error::unavailable("Live updates cannot be reached now."))
            });
        }
        Ok(())
    }
}

impl Drop for Presence {
    fn drop(&mut self) {
        let (live, channel, id) =
            (self.live.clone(), self.channel.clone(), std::mem::take(&mut self.id));
        let go = move || {
            let member = Member { id: id.clone(), info: RawValue::NULL.to_owned() };
            live.hub.members.go(&channel, &id, || {
                // Their own server failing to say so is noticed by the others.
                drop(live.tell_members(&channel, Kind::Left, &member));
            });
        };
        match tokio::runtime::Handle::try_current() {
            Ok(runtime) => drop(runtime.spawn(async move {
                tokio::time::sleep(GRACE).await;
                go();
            })),
            Err(_) => go(),
        }
    }
}
