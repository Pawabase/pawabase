//! Links to files.

#[cfg(feature = "s3")]
use crate::How;
use crate::{
    Storage,
    backend::{Sign, Signed, To},
};
use ax1s_core::{Error, Result};
use std::{future::IntoFuture, pin::Pin, time::Duration};

/// S3 signs for no longer.
const LONGEST: Duration = Duration::from_secs(7 * 86_400);

/// A link to be made, once it is awaited. See [`Storage::link`].
#[must_use = "it is only made with `.await`"]
#[derive(Debug)]
pub struct Link {
    files: Storage,
    name: String,
    time: Duration,
    download: Option<String>,
}

impl Link {
    pub(crate) fn new(files: &Storage, name: String, time: Duration) -> Self {
        Self { files: files.clone(), name, time, download: None }
    }

    /// The browser saves the file under this name, and does not show it.
    pub fn download(mut self, name: impl Into<String>) -> Self {
        self.download = Some(name.into());
        self
    }
}

impl IntoFuture for Link {
    type Output = Result<String>;
    type IntoFuture = Pin<Box<dyn Future<Output = Result<String>> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(async move {
            let name = self.files.full(&self.name)?;
            let to = To::Read { download: self.download };
            Ok(self.files.sign(Sign { name, time: self.time, to }).await?.url)
        })
    }
}

impl Storage {
    /// Signs it where the files are, or here.
    pub(crate) async fn sign(&self, sign: Sign) -> Result<Signed> {
        if sign.time > LONGEST || sign.time.as_secs() == 0 {
            return Err(Error::internal("A link works for one second up to 7 days."));
        }
        if let Some(signed) = self.backend.sign(&sign).await? {
            return Ok(signed);
        }
        let links = self.links.as_ref().ok_or_else(|| {
            Error::internal("This storage makes no links of its own. Say `.links(address, key)`.")
        })?;
        links.sign(sign)
    }
}

/// `attachment; filename="…"`, also for names that are not plain letters.
#[cfg(any(feature = "s3", feature = "http"))]
pub(crate) fn attachment(name: &str) -> String {
    let clean: String = name.chars().filter(|c| !c.is_control()).take(200).collect();
    let plain: String = clean
        .chars()
        .map(|c| if (c.is_ascii_graphic() || c == ' ') && !"\"\\%;".contains(c) { c } else { '_' })
        .collect();
    if plain == clean {
        return format!("attachment; filename=\"{plain}\"");
    }
    format!("attachment; filename=\"{plain}\"; filename*=UTF-8''{}", crate::links::encode(&clean))
}

/// For [`To::Write`], which a browser has to repeat word for word.
#[cfg(feature = "s3")]
pub(crate) fn write_headers(how: &How) -> impl Iterator<Item = (String, String)> {
    let one = |name: &str, value: &Option<String>| value.clone().map(|value| (name.into(), value));
    [one("content-type", &how.content_type), one("cache-control", &how.cache_control)]
        .into_iter()
        .flatten()
}
