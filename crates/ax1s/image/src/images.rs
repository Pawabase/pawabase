//! Pictures for many people at once.

use crate::{Change, Format, Info, Limits};
use ax1s_core::{Error, IntoDuration, IntoSize, Result};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use bytes::Bytes;
use hashbrown::HashMap;
use parking_lot::Mutex;
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, sync::Arc, time::Duration};
use tokio::{
    sync::{OnceCell, OwnedSemaphorePermit, Semaphore},
    time::timeout,
};

/// Makes pictures for many people at once, and keeps what it made in memory.
///
/// ```
/// # tokio::runtime::Runtime::new().unwrap().block_on(async {
/// use ax1s_image::{Change, Image, Images};
///
/// let images = Images::new();
/// let change: Change = "w=200&f=webp".parse()?;
/// let load = async || Image::blank(900, 600, "#ff8800".parse()?).png(); // read your file here
/// let made = images.get("cat-1", &change, load).await?;
/// assert_eq!((made.width, made.height), (200, 133));
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// - The work is done on other threads, one for each processor, and never with more memory than
///   you say. Others wait, and get a 503 when it takes too long.
/// - When a hundred ask for the same picture, it is made once.
#[derive(Clone)]
pub struct Images(Arc<Inner>);

struct Inner {
    limits: Limits,
    turns: Arc<Semaphore>,
    /// One for each megabyte.
    memory: Arc<Semaphore>,
    megabytes: u32,
    wait: Duration,
    sizes: Vec<u32>,
    kept: Mutex<Kept>,
    /// Those that are being made.
    now: Mutex<HashMap<String, Arc<OnceCell<Made>>>>,
}

/// A picture that is ready. With `ax1s-http`, it is an answer.
#[derive(Debug, Clone)]
pub struct Made {
    /// The file.
    pub bytes: Bytes,
    /// What it is.
    pub format: Format,
    /// How wide it is.
    pub width: u32,
    /// How high it is.
    pub height: u32,
    /// Is another for other bytes.
    pub etag: String,
    #[cfg(feature = "http")]
    pub(crate) answer: crate::web::Answer,
}

/// The last ones that were asked for, up to a number of bytes.
struct Kept {
    most: usize,
    bytes: usize,
    clock: u64,
    made: HashMap<String, (Made, u64)>,
    /// By when they were asked for.
    order: BTreeMap<u64, String>,
}

impl Kept {
    fn get(&mut self, name: &str) -> Option<Made> {
        let (made, when) = self.made.get_mut(name)?;
        self.clock += 1;
        if let Some(name) = self.order.remove(when) {
            self.order.insert(self.clock, name);
        }
        *when = self.clock;
        Some(made.clone())
    }

    fn put(&mut self, name: &str, made: Made) {
        // One alone should not push out all others.
        if made.bytes.len() > self.most / 4 || self.made.contains_key(name) {
            return;
        }
        self.clock += 1;
        self.bytes += made.bytes.len();
        self.made.insert(name.into(), (made, self.clock));
        self.order.insert(self.clock, name.into());
        while self.bytes > self.most {
            let Some((_, oldest)) = self.order.pop_first() else { break };
            if let Some((made, _)) = self.made.remove(&oldest) {
                self.bytes -= made.bytes.len();
            }
        }
    }
}

impl Default for Images {
    fn default() -> Self {
        Self::new()
    }
}

impl Images {
    /// One picture for each processor at once, in 512 MB, and 64 MB of finished ones are kept.
    pub fn new() -> Self {
        let cores = std::thread::available_parallelism().map_or(4, usize::from);
        Self(Arc::new(Inner {
            limits: Limits::default(),
            turns: Arc::new(Semaphore::new(cores)),
            memory: Arc::new(Semaphore::new(512)),
            megabytes: 512,
            wait: Duration::from_secs(20),
            sizes: Vec::new(),
            kept: Mutex::new(Kept {
                most: 64 << 20,
                bytes: 0,
                clock: 0,
                made: HashMap::new(),
                order: BTreeMap::new(),
            }),
            now: Mutex::default(),
        }))
    }

    fn edit(mut self, change: impl FnOnce(&mut Inner)) -> Self {
        let inner = Arc::get_mut(&mut self.0);
        change(inner.expect("Images are set up before they are shared"));
        self
    }

    /// What is too much for one picture.
    pub fn limits(self, limits: Limits) -> Self {
        self.edit(|inner| inner.limits = limits)
    }

    /// How many are made at once.
    pub fn at_once(self, count: usize) -> Self {
        self.edit(|inner| inner.turns = Arc::new(Semaphore::new(count.max(1))))
    }

    /// About how much memory all of them take together while they are made. One that needs more
    /// than all of it has it alone.
    #[track_caller]
    pub fn memory(self, most: impl IntoSize) -> Self {
        let megabytes = u32::try_from(most.into_size() >> 20).unwrap_or(1 << 20).clamp(1, 1 << 20);
        self.edit(|inner| {
            inner.megabytes = megabytes;
            inner.memory = Arc::new(Semaphore::new(megabytes as usize));
        })
    }

    /// How many bytes of finished pictures stay in memory. 0 keeps none.
    #[track_caller]
    pub fn keep(self, most: impl IntoSize) -> Self {
        let most = most.into_size();
        self.edit(|inner| inner.kept.get_mut().most = most)
    }

    /// How long someone waits for their turn.
    #[track_caller]
    pub fn wait(self, time: impl IntoDuration) -> Self {
        let time = time.into_duration();
        self.edit(|inner| inner.wait = time)
    }

    /// Only makes these widths and heights. Otherwise anyone can ask for a picture in 4,096
    /// sizes, and keep your server busy with it.
    pub fn sizes(self, sizes: impl IntoIterator<Item = u32>) -> Self {
        let sizes = sizes.into_iter().collect();
        self.edit(|inner| inner.sizes = sizes)
    }

    /// A picture as someone wants it: kept from before, or made now. `name` says which picture it
    /// is, and has to be another one when the file is. `load` gives the file, and only runs when
    /// it is needed.
    pub async fn get<B: Into<Bytes>>(
        &self,
        name: &str,
        change: &Change,
        load: impl AsyncFnOnce() -> Result<B>,
    ) -> Result<Made> {
        let sizes = &self.0.sizes;
        let known = |side: Option<u32>| side.is_none_or(|side| sizes.contains(&side));
        if !sizes.is_empty() && !(known(change.width) && known(change.height)) {
            let list = sizes.iter().map(u32::to_string).collect::<Vec<_>>().join(", ");
            return Err(Error::invalid(format!("Pictures are made in these sizes: {list}."))
                .code("size_not_made"));
        }
        let (webp, avif) = (change.browser.webp, change.browser.avif);
        let auto = matches!(change.format, Some(crate::change::Wanted::Auto));
        let key = match auto {
            true => format!("{webp}{avif} {change} {name}"),
            false => format!("{change} {name}"),
        };
        let found = self.0.kept.lock().get(&key);
        let made = match found {
            Some(made) => made,
            None => self.once(key, change, load).await?,
        };
        #[cfg(feature = "http")]
        let made = made.for_browser(change, auto);
        Ok(made)
    }

    /// Of all who ask at the same time, the first makes it. When they give up, the next does.
    async fn once<B: Into<Bytes>>(
        &self,
        key: String,
        change: &Change,
        load: impl AsyncFnOnce() -> Result<B>,
    ) -> Result<Made> {
        let cell = self.0.now.lock().entry(key.clone()).or_default().clone();
        /// Forgets it when the last one who waits is gone, however that happens.
        struct Waiting<'a>(&'a Inner, String, Option<Arc<OnceCell<Made>>>);
        impl Drop for Waiting<'_> {
            fn drop(&mut self) {
                let mut now = self.0.now.lock();
                drop(self.2.take());
                if now.get(&self.1).is_some_and(|cell| Arc::strong_count(cell) == 1) {
                    now.remove(&self.1);
                }
            }
        }
        let waiting = Waiting(&self.0, key, Some(cell));
        let Some(cell) = &waiting.2 else { unreachable!("it is only taken at the end") };
        let make = async || {
            let bytes: Bytes = load().await?.into();
            let made = self.make(bytes, change).await?;
            self.0.kept.lock().put(&waiting.1, made.clone());
            Ok(made)
        };
        cell.get_or_try_init(make).await.cloned()
    }

    /// Changes a file, within the limits, and without keeping it.
    pub async fn make(&self, bytes: impl Into<Bytes>, change: &Change) -> Result<Made> {
        let bytes = bytes.into();
        let info = Info::within(&bytes, &self.0.limits)?;
        let room = self.room(&info).await?;
        let (limits, change) = (self.0.limits, change.clone());
        tokio::task::spawn_blocking(move || {
            // It keeps its place until it is done, also when nobody waits for it.
            let _room = room;
            let (bytes, format, (width, height)) = change.make_within(&bytes, &limits)?;
            let hash = Sha256::digest(&bytes);
            Ok(Made {
                etag: format!("\"{}\"", URL_SAFE_NO_PAD.encode(&hash[..16])),
                bytes: bytes.into(),
                format,
                width,
                height,
                #[cfg(feature = "http")]
                answer: crate::web::Answer::default(),
            })
        })
        .await?
    }

    /// Waits until there is a processor and memory for it.
    async fn room(&self, info: &Info) -> Result<[OwnedSemaphorePermit; 2]> {
        let pixels = match info.moving {
            // How many pictures it has is only known at the end.
            true => self.0.limits.pixels,
            false => u64::from(info.width) * u64::from(info.height),
        };
        // Four bytes for each, and as much again to work with.
        let need = u32::try_from(((pixels * 8) >> 20) + 4).unwrap_or(u32::MAX);
        let need = need.min(self.0.megabytes);
        let room = async {
            let memory = self.0.memory.clone().acquire_many_owned(need).await?;
            Ok([memory, self.0.turns.clone().acquire_owned().await?])
        };
        timeout(self.0.wait, room).await.unwrap_or_else(|_| {
            Err(Error::unavailable("Too many pictures are being made. Try again in a moment."))
        })
    }
}
