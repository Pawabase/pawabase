//! Files that a browser sends straight to the storage.

use crate::{
    How, Storage,
    backend::{Sign, Signed, To},
    put::{checked, how},
    writer::{LEAST, MOST, PART},
};
use ax1s_core::{Error, IntoDuration, Result};
use serde::Serialize;
use std::{collections::BTreeMap, future::IntoFuture, pin::Pin, time::Duration};

/// More links than this make the answer long, so the parts get larger instead.
const LINKS: u64 = 1000;

/// What a browser needs to send a file straight to the storage. Give it to the browser as JSON;
/// `js/upload.js` does the rest, several parts at once and each again when it fails:
///
/// ```js
/// const upload = await (await fetch("/uploads", { method: "POST", … })).json();
/// await send(file, upload, { progress: (part) => { … } });
/// ```
///
/// Then ask your app to call [`Storage::finish_upload`], which makes it a file and says what it is.
#[derive(Debug, Clone, Serialize)]
pub struct Upload {
    /// What the file will be called.
    pub name: String,
    /// The upload, when it goes in parts.
    pub id: Option<String>,
    /// How many bytes each part has. The last has what is left.
    pub part_size: u64,
    /// Where each part goes, with `PUT`.
    pub links: Vec<String>,
    /// What to send along with each.
    pub headers: BTreeMap<String, String>,
}

/// An upload to be prepared, once it is awaited. See [`Storage::upload`].
#[must_use = "it is only prepared with `.await`"]
#[derive(Debug)]
pub struct NewUpload {
    files: Storage,
    name: String,
    size: u64,
    how: How,
    time: Duration,
}

how!(NewUpload);

impl NewUpload {
    pub(crate) fn new(files: &Storage, name: String, size: u64) -> Self {
        let time = Duration::from_secs(3600);
        Self { files: files.clone(), name, size, how: How::default(), time }
    }

    /// How long the links work: an hour without this.
    #[track_caller]
    pub fn time(mut self, time: impl IntoDuration) -> Self {
        self.time = time.into_duration();
        self
    }

    async fn go(self) -> Result<Upload> {
        let Self { files, name, size, how, time } = self;
        let (full, how) = (files.full(&name)?, checked(how, &name)?);
        if size <= 2 * PART as u64 {
            let to = To::Write { size, how };
            let Signed { url, headers } = files.sign(Sign { name: full, time, to }).await?;
            return Ok(Upload { name, id: None, part_size: size, links: vec![url], headers });
        }
        const MB: u64 = 1 << 20;
        let part_size = (size.div_ceil(LINKS).div_ceil(MB) * MB).max(PART as u64);
        if part_size > 5 << 30 {
            return Err(Error::too_large("A file can have 5 TB."));
        }
        debug_assert!(part_size >= LEAST as u64 && size.div_ceil(part_size) <= u64::from(MOST));
        let id = files.backend.start(&full, &how, part_size).await?;
        let mut links = Vec::new();
        for (number, start) in (1..).zip((0..size).step_by(part_size as usize)) {
            let to = To::Part { id: id.clone(), number, size: part_size.min(size - start) };
            links.push(files.sign(Sign { name: full.clone(), time, to }).await?.url);
        }
        Ok(Upload { name, id: Some(id), part_size, links, headers: BTreeMap::new() })
    }
}

impl IntoFuture for NewUpload {
    type Output = Result<Upload>;
    type IntoFuture = Pin<Box<dyn Future<Output = Result<Upload>> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(self.go())
    }
}
