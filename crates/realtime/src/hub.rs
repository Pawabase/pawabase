//! Who is on which channel, who is present, and handing a message to all of them.
//!
//! Frames are put in queues while the channel is held, which never waits, so joins, leaves and messages arrive in the order they happened.

use std::{collections::{BTreeMap, HashMap, VecDeque}, sync::{Arc, Mutex, RwLock, atomic::{AtomicU64, Ordering}}};
use axum::extract::ws::Utf8Bytes;
use kernel::{Error, Result};
use serde::Serialize;
use serde_json::{Map, Value, json};
use crate::{conn::Conn, held, limits::Limits};

#[derive(Clone, Debug, Serialize)]
pub struct Member { pub presence_ref: String, pub connection_id: String, pub user_id: Option<String>, pub meta: Map<String, Value>, pub online_at: String }
#[derive(Default)]
struct Channel { on: HashMap<String, On>, present: BTreeMap<String, Member> }
struct On { conn: Arc<Conn>, sees_presence: bool }

#[derive(Default)]
pub struct Hub {
    conns: RwLock<HashMap<String, Arc<Conn>>>,
    channels: RwLock<HashMap<String, Channel>>,
    counted: Mutex<HashMap<String, usize>>,
    pub messages: AtomicU64,
    pub delivered: AtomicU64,
    pub refused: AtomicU64,
    /// Messages a slow reader did not get.
    pub dropped: AtomicU64,
    /// What each channel carried since the start, and the last things that were told: for Studio.
    seen: Mutex<HashMap<String, Seen>>,
    recent: Mutex<VecDeque<Delivery>>,
}
#[derive(Clone, Debug, Default, Serialize)] pub struct Seen { pub published: u64, pub delivered: u64, pub last_at: i64 }
#[derive(Clone, Debug, Serialize)] pub struct Delivery { pub channel: String, pub event: String, pub delivered: usize, pub dropped: usize, pub failed: usize, pub at: chrono::DateTime<chrono::Utc> }
const MOST_SEEN: usize = 5_000;
const RECENT: usize = 200;
/// Takes a message to everyone on a channel. One server hands it to its own; several would pass it on to each other here.
#[async_trait::async_trait]
pub trait Fanout: Send + Sync { async fn send(&self, hub: &Hub, channel: &str, frame: Utf8Bytes); }
pub struct Here;
#[async_trait::async_trait]
impl Fanout for Here { async fn send(&self, hub: &Hub, channel: &str, frame: Utf8Bytes) { hub.deliver(channel, &frame); } }

#[derive(serde::Deserialize)] struct Named<'a> { #[serde(borrow, default)] event: std::borrow::Cow<'a, str> }
macro_rules! read { ($lock:expr) => { $lock.read().unwrap_or_else(|e| e.into_inner()) } }
macro_rules! write { ($lock:expr) => { $lock.write().unwrap_or_else(|e| e.into_inner()) } }

fn diff(name: &str, joins: &[&Member], leaves: &[&Member]) -> Utf8Bytes { json!({"type": "presence_diff", "channel": name, "joins": joins, "leaves": leaves}).to_string().into() }
impl Channel { fn tell_presence(&self, frame: &Utf8Bytes) { for on in self.on.values().filter(|on| on.sees_presence) { on.conn.send(frame); } } }

impl Hub {
    /// Lets a connection in, if there is room for it.
    pub fn admit(&self, conn: &Arc<Conn>, limits: &Limits) -> Result<()> {
        let who = conn.who();
        let full = |what: &str| Error::unavailable(format!("Too many connections {what}. Try again later.")).code("capacity");
        let mut conns = write!(self.conns);
        if conns.len() >= limits.connections { return Err(full("are open")); }
        if !who.service() {
            self.count(conn, format!("address:{}", who.ctx.ip), limits.per_address).map_err(|_| full("from this address"))?;
            if let Some(person) = who.person() && self.count(conn, person, limits.per_person).is_err() { self.uncount(conn, |_| true); return Err(full("for this account")); }
        }
        conns.insert(conn.id.clone(), conn.clone());
        Ok(())
    }
    pub fn count(&self, conn: &Conn, word: String, most: usize) -> Result<(), ()> {
        let mut counted = held(&self.counted);
        let n = counted.entry(word.clone()).or_default();
        if *n >= most { return Err(()); }
        *n += 1;
        held(&conn.counted).push(word);
        Ok(())
    }
    pub fn uncount(&self, conn: &Conn, which: impl Fn(&str) -> bool) {
        let mut counted = held(&self.counted);
        held(&conn.counted).retain(|word| {
            if !which(word) { return true; }
            if let Some(n) = counted.get_mut(word) { *n -= 1; if *n == 0 { counted.remove(word); } }
            false
        });
    }
    /// A connection went away.
    pub fn drop(&self, conn: &Conn) {
        conn.closed.cancel();
        if write!(self.conns).remove(&conn.id).is_none() { return; }
        self.uncount(conn, |_| true);
        let on = std::mem::take(&mut *held(&conn.channels));
        for channel in on { self.leave(conn, &channel); }
    }
    pub fn all(&self) -> Vec<Arc<Conn>> { read!(self.conns).values().cloned().collect() }

    /// Puts a connection on a channel; with `presence`, it is told who is there now.
    pub fn join(&self, conn: &Arc<Conn>, name: &str, sees_presence: bool, limits: &Limits) -> Result<()> {
        let mut on = held(&conn.channels);
        if !on.iter().any(|c| c == name) {
            if on.len() >= limits.channels { return Err(Error::forbidden(format!("One connection can be on {} channels at most.", limits.channels)).code("capacity")); }
            on.push(name.to_owned());
        }
        drop(on);
        write!(self.channels).entry(name.to_owned()).or_default().on.insert(conn.id.clone(), On { conn: conn.clone(), sees_presence });
        // it closed meanwhile, and `drop` may have been here already
        if conn.closed.is_cancelled() { self.leave(conn, name); }
        Ok(())
    }
    pub fn tell_present(&self, conn: &Conn, name: &str) {
        let channels = read!(self.channels);
        let members: Vec<&Member> = channels.get(name).map(|c| c.present.values().collect()).unwrap_or_default();
        conn.say(json!({"type": "presence_state", "channel": name, "members": members}));
    }
    pub fn leave(&self, conn: &Conn, name: &str) {
        held(&conn.channels).retain(|c| c != name);
        let mut channels = write!(self.channels);
        let Some(channel) = channels.get_mut(name) else { return };
        channel.on.remove(&conn.id);
        if let Some(gone) = channel.present.remove(&conn.id) { channel.tell_presence(&diff(name, &[], &[&gone])); }
        if channel.on.is_empty() { channels.remove(name); }
    }
    pub fn track(&self, conn: &Conn, name: &str, meta: Map<String, Value>, limits: &Limits) -> Result<()> {
        let mut channels = write!(self.channels);
        let Some(channel) = channels.get_mut(name).filter(|c| c.on.contains_key(&conn.id)) else { return Err(Error::forbidden("Subscribe to the channel first.")) };
        let before = channel.present.get(&conn.id);
        if before.is_none() && channel.present.len() >= limits.present { return Err(Error::forbidden("This channel shows no more people.").code("capacity")); }
        let member = Member { presence_ref: conn.id.clone(), connection_id: conn.id.clone(), user_id: conn.who().user_id().map(str::to_owned), meta, online_at: before.map_or_else(|| chrono::Utc::now().to_rfc3339(), |m| m.online_at.clone()) };
        let frame = diff(name, &[&member], &[]);
        channel.present.insert(conn.id.clone(), member);
        channel.tell_presence(&frame);
        Ok(())
    }
    /// The channel's rule changed what this connection may see of presence.
    pub fn set_presence(&self, conn: &Conn, name: &str, sees: bool) {
        let mut channels = write!(self.channels);
        let Some(channel) = channels.get_mut(name) else { return };
        if let Some(on) = channel.on.get_mut(&conn.id) { on.sees_presence = sees; }
        if !sees && let Some(gone) = channel.present.remove(&conn.id) { channel.tell_presence(&diff(name, &[], &[&gone])); }
    }
    pub fn present(&self, name: &str) -> Vec<Member> { read!(self.channels).get(name).map(|c| c.present.values().cloned().collect()).unwrap_or_default() }
    pub fn deliver(&self, name: &str, frame: &Utf8Bytes) {
        let (sent, on) = { let channels = read!(self.channels); channels.get(name).map_or((0, 0), |channel| (channel.on.values().filter(|on| on.conn.send(frame)).count(), channel.on.len())) };
        self.delivered.fetch_add(sent as u64, Ordering::Relaxed);
        self.dropped.fetch_add((on - sent) as u64, Ordering::Relaxed);
        let event = serde_json::from_str::<Named>(frame).map(|n| n.event.into_owned()).unwrap_or_default();
        self.saw(name, &event, sent, on - sent);
    }
    /// Remembers that something was told on a channel.
    pub fn saw(&self, name: &str, event: &str, delivered: usize, dropped: usize) {
        let now = chrono::Utc::now();
        let mut seen = held(&self.seen);
        if seen.len() >= MOST_SEEN && !seen.contains_key(name) { let old = now.timestamp() - 3600; seen.retain(|_, s| s.last_at > old); }
        if seen.len() < MOST_SEEN || seen.contains_key(name) { let s = seen.entry(name.to_owned()).or_default(); *s = Seen { published: s.published + 1, delivered: s.delivered + delivered as u64, last_at: now.timestamp() }; }
        drop(seen);
        let mut recent = held(&self.recent);
        if recent.len() == RECENT { recent.pop_front(); }
        recent.push_back(Delivery { channel: name.into(), event: event.into(), delivered, dropped, failed: 0, at: now });
    }
    pub fn seen(&self) -> HashMap<String, Seen> { held(&self.seen).clone() }
    pub fn recent(&self) -> Vec<Delivery> { held(&self.recent).iter().rev().cloned().collect() }
    pub fn on(&self, name: &str) -> usize { read!(self.channels).get(name).map_or(0, |c| c.on.len()) }
    pub fn listeners(&self, name: &str) -> Vec<Arc<Conn>> { read!(self.channels).get(name).map(|c| c.on.values().map(|on| on.conn.clone()).collect()).unwrap_or_default() }
    /// Channels in use: name, listeners, people present.
    pub fn busy(&self) -> Vec<(String, usize, usize)> { read!(self.channels).iter().map(|(name, c)| (name.clone(), c.on.len(), c.present.len())).collect() }
    pub fn stats(&self) -> Value {
        let channels = read!(self.channels);
        json!({
            "connections": read!(self.conns).len(), "channels": channels.len(), "subscriptions": channels.values().map(|c| c.on.len()).sum::<usize>(),
            "messages": self.messages.load(Ordering::Relaxed), "delivered": self.delivered.load(Ordering::Relaxed), "refused": self.refused.load(Ordering::Relaxed), "dropped": self.dropped.load(Ordering::Relaxed),
        })
    }
}
