//! What every part of the storage service shares: its limits, and the one long-lived `Files`
//! value.
//!
//! `Files` is built once by [`crate::files::install_with`] and handed to every handler as axum state.
//! The other modules add their own methods to it in `impl Files` blocks next to the code they
//! belong to, so this file only says what is held, not what is done with it.

use std::{
    path::PathBuf,
    sync::{Arc, atomic::AtomicU64},
    time::Duration,
};

use crate::engine::App;
use arc_swap::ArcSwap;
use axum::extract::State;
use tokio::sync::{Notify, Semaphore};

use crate::files::{buckets::cache::Buckets, store::Store};

/// How handlers receive the service.
pub type FilesState = State<Arc<Files>>;

/// How much this server takes on at once, and how patient it is. Not a project setting: the
/// defaults fit every project so far.
#[derive(Clone, Debug)]
pub struct Limits {
    /// Files coming in at once; more wait a little and are then asked to come back.
    pub uploads: usize,
    /// How long an upload may send nothing.
    pub idle: Duration,
    /// How long the bytes of a file that was replaced or deleted stay, for those still reading
    /// them.
    pub linger: Duration,
    pub sweep: Duration,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            uploads: 64,
            idle: Duration::from_secs(60),
            linger: Duration::from_secs(60),
            sweep: Duration::from_secs(30),
        }
    }
}

/// The storage service of one project: its store, its buckets, and what bounds the work.
pub struct Files {
    pub(crate) app: Arc<App>,
    pub(crate) limits: Limits,
    pub(crate) store: Arc<dyn Store>,
    /// Files on their way in.
    pub(crate) tmp: PathBuf,
    /// Pictures made of others.
    pub(crate) cache: PathBuf,
    pub(crate) pictures: Arc<Semaphore>,
    /// A bucket's own line for its pictures, and how long the line is.
    pub(crate) lines: std::sync::Mutex<std::collections::HashMap<String, (usize, Arc<Semaphore>)>>,
    pub(crate) buckets: ArcSwap<Buckets>,
    pub(crate) uploads: Semaphore,
    pub(crate) sweep: Notify,
    pub(crate) link_key: [u8; 32],
    pub(crate) refused: AtomicU64,
}
