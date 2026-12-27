//! Who is signed in, and where.

use crate::{
    Grants, Proof,
    secret::{Secret, Ticket, same},
    store::{FOREVER, Record, Store, after, now},
};
use ax1s_core::{IntoDuration, OrError, Result};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value};
use std::time::Duration;

const PREFIX: &str = "ses";

/// One device where someone is signed in.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Session {
    /// Its name. This is no secret: show it in a list of devices, and end it with it.
    #[serde(default)]
    pub id: String,
    /// The id of the user.
    pub user: String,
    /// When they signed in, in milliseconds since 1970.
    pub created: i64,
    /// When it was used last, to about a minute.
    pub used: i64,
    /// What they showed, and when.
    pub proofs: Vec<(Proof, i64)>,
    /// What they may do.
    #[serde(default, skip_serializing_if = "Grants::is_empty")]
    pub grants: Grants,
    /// They still have to show a second proof.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub pending: bool,
    /// The address they came from.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ip: Option<String>,
    /// The browser or app they use.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub agent: Option<String>,
    /// Who really is behind it, when someone of your team acts as this user.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub actor: Option<String>,
    /// When it is over at the latest, when that is sooner than usual.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub until: Option<i64>,
    /// What you keep with it.
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub data: Map<String, Value>,
}

/// What is in the store.
#[derive(Serialize, Deserialize)]
struct Kept {
    hash: String,
    #[serde(flatten)]
    session: Session,
}

impl Session {
    /// For this user, with nothing shown yet.
    pub fn of(user: impl ToString) -> Self {
        Self {
            id: String::new(),
            user: user.to_string(),
            created: now(),
            used: now(),
            proofs: Vec::new(),
            grants: Grants::new(),
            pending: false,
            ip: None,
            agent: None,
            actor: None,
            until: None,
            data: Map::new(),
        }
    }

    /// Whether they showed something in this time.
    pub fn fresh(&self, time: Duration) -> bool {
        let since = now() - i64::try_from(time.as_millis()).unwrap_or(FOREVER);
        self.proofs.iter().any(|(_, when)| *when >= since)
    }

    /// Whether they showed two kinds of proof. See [`Proof::two`].
    pub fn two(&self) -> bool {
        Proof::two(&self.proofs.iter().map(|(proof, _)| proof.clone()).collect::<Vec<_>>())
    }

    /// Something you kept with it.
    pub fn get<T: DeserializeOwned>(&self, name: &str) -> Option<T> {
        serde_json::from_value(self.data.get(name)?.clone()).ok()
    }
}

/// Sessions: a random token for the browser or app, and everything else in the store, where only
/// a hash of the token is. A stolen database opens nothing, and ending a session works at once.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Session, Sessions, Store};
///
/// let sessions = Sessions::new(&Store::memory());
/// let (session, token) = sessions.start(Session::of(42)).await?;
///
/// let found = sessions.find(token.show()).await?.unwrap();
/// assert_eq!(found.user, "42");
///
/// sessions.end(&found.user, &session.id).await?;
/// assert!(sessions.find(token.show()).await?.is_none());
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
#[derive(Clone)]
pub struct Sessions {
    store: Store,
    stay: Duration,
    idle: Duration,
}

/// How long there is to show the second proof.
const PENDING: Duration = Duration::from_secs(10 * 60);

fn name(id: &str) -> String {
    format!("session:{id}")
}

impl Sessions {
    /// They last 30 days, and 14 when nobody uses them.
    pub fn new(store: &Store) -> Self {
        let day = Duration::from_secs(24 * 3600);
        Self { store: store.clone(), stay: 30 * day, idle: 14 * day }
    }

    /// How long one lasts at most.
    #[track_caller]
    pub fn stay(mut self, time: impl IntoDuration) -> Self {
        self.stay = time.into_duration();
        self
    }

    /// How long one lasts when nobody uses it.
    #[track_caller]
    pub fn idle(mut self, time: impl IntoDuration) -> Self {
        self.idle = time.into_duration();
        self
    }

    #[cfg(feature = "http")]
    pub(crate) fn is(token: &str) -> bool {
        token.starts_with("ses_")
    }

    fn ends(&self, session: &Session) -> i64 {
        let millis = |time: Duration| i64::try_from(time.as_millis()).unwrap_or(FOREVER);
        if session.pending {
            return session.created.saturating_add(millis(PENDING));
        }
        let last = session.created.saturating_add(millis(self.stay));
        last.min(after(self.idle)).min(session.until.unwrap_or(FOREVER)).min(FOREVER)
    }

    /// Starts one, and gives it a name. The token is only here: hand it over.
    pub async fn start(&self, mut session: Session) -> Result<(Session, Secret)> {
        let (ticket, token) = Ticket::new(PREFIX);
        session.id = ticket.id;
        let ends = self.ends(&session);
        let owner = name(&session.user);
        let kept = Kept { hash: ticket.hash, session };
        self.store.put(&name(&kept.session.id), &owner, ends, &kept).await?;
        Ok((kept.session, token))
    }

    async fn read(&self, id: &str) -> Result<Option<(Kept, Record)>> {
        let found = self.store.get::<Kept>(&name(id)).await?;
        Ok(found.map(|(mut kept, record)| {
            kept.session.id = id.into();
            (kept, record)
        }))
    }

    /// The session of a token. It may still be waiting for the second proof: look at `pending`.
    pub async fn find(&self, token: &str) -> Result<Option<Session>> {
        let Some(ticket) = Ticket::read(PREFIX, token) else { return Ok(None) };
        let Some((mut kept, mut record)) = self.read(&ticket.id).await? else { return Ok(None) };
        if !same(&kept.hash, &ticket.hash) {
            return Ok(None);
        }
        // Not every request writes: once a minute is enough, or less when it lasts less.
        let step = (self.idle / 20).min(Duration::from_secs(60)).as_millis() as i64;
        if !kept.session.pending && now() - kept.session.used >= step {
            kept.session.used = now();
            record.ends = self.ends(&kept.session);
            // When someone else was faster, they noted the same.
            self.store.change(&record, &kept).await?;
        }
        Ok(Some(kept.session))
    }

    /// Changes one, with a function that may run again when someone else changed it too.
    pub async fn change(&self, id: &str, change: impl Fn(&mut Session)) -> Result<Session> {
        self.edit(id, None, change).await
    }

    /// Changes one and gives it a new token. The old token is over at once. This is right whenever
    /// someone can do more than before, so that a token from before is worth nothing.
    pub async fn renew(
        &self,
        id: &str,
        change: impl Fn(&mut Session),
    ) -> Result<(Session, Secret)> {
        let (ticket, token) = Ticket::again(PREFIX, id.into());
        Ok((self.edit(id, Some(ticket.hash), change).await?, token))
    }

    async fn edit(
        &self,
        id: &str,
        hash: Option<String>,
        change: impl Fn(&mut Session),
    ) -> Result<Session> {
        loop {
            let found = self.read(id).await?;
            let (mut kept, mut record) = found.or_unauthorized("Sign in again.")?;
            let user = kept.session.user.clone();
            change(&mut kept.session);
            // It stays theirs, under its name.
            (kept.session.user, kept.session.id) = (user, id.into());
            if let Some(hash) = &hash {
                kept.hash.clone_from(hash);
            }
            record.ends = self.ends(&kept.session);
            if self.store.change(&record, &kept).await? {
                return Ok(kept.session);
            }
        }
    }

    /// Where this user is signed in, the last used first.
    pub async fn list(&self, user: impl ToString) -> Result<Vec<Session>> {
        let found = self.store.list::<Kept>(&name(&user.to_string())).await?;
        let mut list: Vec<Session> = found
            .into_iter()
            .filter(|(kept, _)| !kept.session.pending)
            .map(|(kept, record)| Session {
                id: record.name["session:".len()..].into(),
                ..kept.session
            })
            .collect();
        list.sort_by_key(|session| std::cmp::Reverse((session.used, session.created)));
        Ok(list)
    }

    /// Ends one of this user's, and says whether there was one. Those of others stay.
    pub async fn end(&self, user: impl ToString, id: &str) -> Result<bool> {
        match self.read(id).await? {
            Some((kept, _)) if kept.session.user == user.to_string() => {
                self.store.remove(&name(id)).await
            }
            _ => Ok(false),
        }
    }

    /// Ends all of them, or all but this one, and says how many. For a new password, a lost phone.
    pub async fn end_all(&self, user: impl ToString, except: Option<&str>) -> Result<usize> {
        let except = except.map(name);
        self.store.remove_all(&name(&user.to_string()), except.as_deref()).await
    }

    /// Changes what a user may do, wherever they are signed in.
    pub async fn allow(&self, user: impl ToString, may: impl Into<Grants>) -> Result {
        let may = may.into();
        for (_, record) in self.store.list::<Kept>(&name(&user.to_string())).await? {
            let changed = self.change(&record.name["session:".len()..], |session| {
                session.grants = may.clone();
            });
            match changed.await {
                Err(error) if error.status() == 401 => {} // It just ended.
                other => drop(other?),
            }
        }
        Ok(())
    }
}
