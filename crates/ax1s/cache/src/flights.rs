//! One load at a time for each key: the first to ask loads, the others wait for what comes out.

use ax1s_core::{Error, Kind, Result};
use parking_lot::Mutex;
use std::{
    borrow::Borrow,
    collections::HashMap,
    hash::Hash,
    sync::{
        Arc,
        atomic::{AtomicU64, AtomicUsize, Ordering::SeqCst},
    },
};
use tokio::sync::watch;

type Outcome<V> = Option<std::result::Result<V, Arc<Failure>>>;

/// The loads that are going on. Each is here only while someone is loading.
pub(crate) struct Flights<K, V> {
    going: Mutex<HashMap<K, Flight<V>>>,
    count: AtomicUsize,
    ids: AtomicU64,
    landed: AtomicU64,
}

struct Flight<V> {
    id: u64,
    tags: Vec<String>,
    outcome: watch::Receiver<Outcome<V>>,
}

impl<K, V> Default for Flights<K, V> {
    fn default() -> Self {
        Self {
            going: Mutex::default(),
            count: AtomicUsize::new(0),
            ids: AtomicU64::new(0),
            landed: AtomicU64::new(0),
        }
    }
}

/// What to do about a missing value.
pub(crate) enum Turn<'a, K: Hash + Eq, V> {
    /// Load it, and tell the others.
    Lead(Lead<'a, K, V>),
    /// Someone else is loading it.
    Wait(Waiting<V>),
}

impl<K: Hash + Eq, V> Flights<K, V> {
    pub fn join(&self, key: &K, tags: &[String]) -> Turn<'_, K, V>
    where
        K: Clone,
    {
        let mut going = self.going.lock();
        if let Some(flight) = going.get(key) {
            return Turn::Wait(Waiting(flight.outcome.clone()));
        }
        let (tell, outcome) = watch::channel(None);
        let id = self.ids.fetch_add(1, SeqCst);
        going.insert(key.clone(), Flight { id, tags: tags.to_vec(), outcome });
        self.count.store(going.len(), SeqCst);
        Turn::Lead(Lead { flights: self, key: key.clone(), id, tell, landed: false })
    }

    /// The value has changed: what is being loaded now is not to be kept, and whoever asks from
    /// here on loads again.
    pub fn forget<Q: Hash + Eq + ?Sized>(&self, key: &Q)
    where
        K: Borrow<Q>,
    {
        if self.count.load(SeqCst) > 0 {
            let mut going = self.going.lock();
            going.remove(key);
            self.count.store(going.len(), SeqCst);
        }
    }

    /// The same for every load that `changed` says yes to, given its key and tags.
    pub fn forget_where(&self, changed: impl Fn(&K, &[String]) -> bool) {
        if self.count.load(SeqCst) > 0 {
            let mut going = self.going.lock();
            going.retain(|key, flight| !changed(key, &flight.tags));
            self.count.store(going.len(), SeqCst);
        }
    }

    /// How many loads ended so far. If it did not change, neither did what they would have kept.
    pub fn landed(&self) -> u64 {
        self.landed.load(SeqCst)
    }

    fn land(&self, key: &K, id: u64) -> bool {
        self.landed.fetch_add(1, SeqCst);
        let mut going = self.going.lock();
        let ours = going.get(key).is_some_and(|flight| flight.id == id);
        if ours {
            going.remove(key);
            self.count.store(going.len(), SeqCst);
        }
        ours
    }
}

/// The one that loads. Dropped without an outcome, it lets one of the others take over.
pub(crate) struct Lead<'a, K: Hash + Eq, V> {
    flights: &'a Flights<K, V>,
    key: K,
    id: u64,
    tell: watch::Sender<Outcome<V>>,
    landed: bool,
}

impl<K: Hash + Eq, V> Lead<'_, K, V> {
    /// Tells those who wait. Gives `false` when the key changed meanwhile, so that what was kept
    /// must be removed again.
    pub fn finish(mut self, outcome: Result<&V, &Error>) -> bool
    where
        V: Clone,
    {
        self.landed = true;
        let current = self.flights.land(&self.key, self.id);
        if self.tell.receiver_count() > 0 {
            let outcome = outcome.cloned().map_err(|error| Arc::new(Failure::of(error)));
            self.tell.send_replace(Some(outcome));
        }
        current
    }
}

impl<K: Hash + Eq, V> Drop for Lead<'_, K, V> {
    fn drop(&mut self) {
        if !self.landed {
            self.flights.land(&self.key, self.id);
        }
    }
}

pub(crate) struct Waiting<V>(watch::Receiver<Outcome<V>>);

impl<V: Clone> Waiting<V> {
    /// What the other one loaded, or nothing when it gave up.
    pub async fn outcome(mut self) -> Option<Result<V>> {
        let outcome = self.0.wait_for(Option::is_some).await.ok()?.clone()?;
        Some(outcome.map_err(|failure| failure.error()))
    }
}

/// An error that can be given to many. Of the cause, only its text is left.
struct Failure {
    kind: Kind,
    code: String,
    message: String,
    details: Option<serde_json::Value>,
    cause: Option<String>,
}

impl Failure {
    fn of(error: &Error) -> Self {
        Self {
            kind: error.kind(),
            code: error.code_str().to_owned(),
            message: error.message().to_owned(),
            details: error.details_ref().cloned(),
            cause: error.source().map(ToString::to_string),
        }
    }

    fn error(&self) -> Error {
        let mut error = Error::new(self.kind, self.message.clone()).code(self.code.clone());
        if let Some(details) = &self.details {
            error = error.details(details.clone());
        }
        match &self.cause {
            Some(cause) => error.because(cause.clone()),
            None => error,
        }
    }
}
