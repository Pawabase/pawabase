//! Where a bucket is, and how to get in.

use super::keys::{Credentials, Keys};
use ax1s_core::{IntoDuration, Result};
use std::{fmt, time::Duration};

/// A bucket in S3, or in something that speaks its language.
///
/// ```no_run
/// use ax1s_storage::{S3, Storage};
///
/// # let (id, secret) = ("", "");
/// // With AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY from the environment:
/// let files = Storage::s3(S3::aws("my-files", "eu-west-1"))?;
///
/// // Or with keys of your own:
/// let files = Storage::s3(S3::r2("my-files", "my-account").key(id, secret))?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[must_use]
pub struct S3 {
    pub(super) bucket: String,
    pub(super) region: String,
    pub(super) address: String,
    /// The bucket stands in the name of the host, and not in the path.
    pub(super) in_host: bool,
    pub(super) plain: bool,
    pub(super) keys: Option<Keys>,
    pub(super) tries: u32,
    pub(super) timeout: Duration,
    pub(super) headers: Vec<(String, String)>,
    pub(super) remove_one_by_one: bool,
}

impl S3 {
    fn new(bucket: impl Into<String>, region: &str, address: String, in_host: bool) -> Self {
        Self {
            bucket: bucket.into(),
            region: region.into(),
            address,
            in_host,
            plain: false,
            keys: None,
            tries: 4,
            timeout: Duration::from_secs(30),
            headers: Vec::new(),
            remove_one_by_one: false,
        }
    }

    /// Amazon S3: `S3::aws("my-files", "eu-west-1")`.
    pub fn aws(bucket: impl Into<String>, region: &str) -> Self {
        let end = if region.starts_with("cn-") { "amazonaws.com.cn" } else { "amazonaws.com" };
        Self::new(bucket, region, format!("https://s3.{region}.{end}"), true)
    }

    /// Cloudflare R2, with the id of your account.
    pub fn r2(bucket: impl Into<String>, account: &str) -> Self {
        let address = format!("https://{account}.r2.cloudflarestorage.com");
        Self::new(bucket, "auto", address, false)
    }

    /// Backblaze B2: `S3::b2("my-files", "eu-central-003")`.
    pub fn b2(bucket: impl Into<String>, region: &str) -> Self {
        Self::new(bucket, region, format!("https://s3.{region}.backblazeb2.com"), true)
    }

    /// DigitalOcean Spaces: `S3::spaces("my-files", "fra1")`.
    pub fn spaces(bucket: impl Into<String>, region: &str) -> Self {
        Self::new(bucket, region, format!("https://{region}.digitaloceanspaces.com"), true)
    }

    /// Wasabi: `S3::wasabi("my-files", "eu-central-1")`.
    pub fn wasabi(bucket: impl Into<String>, region: &str) -> Self {
        Self::new(bucket, region, format!("https://s3.{region}.wasabisys.com"), true)
    }

    /// Google Cloud Storage, with an HMAC key: "Interoperability" in its settings.
    pub fn google(bucket: impl Into<String>) -> Self {
        let address = "https://storage.googleapis.com".into();
        Self { remove_one_by_one: true, ..Self::new(bucket, "auto", address, false) }
    }

    /// Anything else that speaks the language of S3: `S3::at("https://s3.example.com", "my-files")`.
    pub fn at(address: impl Into<String>, bucket: impl Into<String>) -> Self {
        Self::new(bucket, "us-east-1", address.into(), false)
    }

    /// The region that is signed, when it is another one.
    pub fn region(mut self, region: impl Into<String>) -> Self {
        self.region = region.into();
        self
    }

    /// Whether the bucket stands in the host, `my-files.s3.example.com`, or in the path.
    pub fn bucket_in_host(mut self, yes: bool) -> Self {
        self.in_host = yes;
        self
    }

    /// Lets the address begin with `http://`, for a server in your own network. Files are then
    /// sent for everyone in between to read.
    pub fn without_tls(mut self) -> Self {
        self.plain = true;
        self
    }

    /// The key and its secret. Without this they come from the environment, as
    /// `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and `AWS_SESSION_TOKEN`.
    pub fn key(self, id: impl Into<String>, secret: impl Into<String>) -> Self {
        self.credentials(Credentials::new(id, secret))
    }

    /// The same with [`Credentials`], which can have a session token.
    pub fn credentials(mut self, credentials: Credentials) -> Self {
        self.keys = Some(Keys::fixed(credentials));
        self
    }

    /// Asks this function for the key, and again five minutes before it ends. One at a time.
    ///
    /// ```
    /// use ax1s_storage::{Credentials, S3};
    /// use std::time::{Duration, SystemTime};
    ///
    /// let s3 = S3::aws("my-files", "eu-west-1").ask(async || {
    ///     // Ask your server, or the token service of AWS …
    ///     let ends = SystemTime::now() + Duration::from_secs(3600);
    ///     Ok(Credentials::new("id", "secret").session("token").until(ends))
    /// });
    /// ```
    pub fn ask<F, Later>(mut self, ask: F) -> Self
    where
        F: Fn() -> Later + Send + Sync + 'static,
        Later: Future<Output = Result<Credentials>> + Send + 'static,
    {
        self.keys = Some(Keys::asked(ask));
        self
    }

    /// How often something is tried, when it is safe to do it again: 4 times without this.
    pub fn tries(mut self, count: u32) -> Self {
        self.tries = count.max(1);
        self
    }

    /// How long to wait for an answer, and for each next piece of one: 30 seconds without this.
    /// Sending a large part gets more, by its size.
    #[track_caller]
    pub fn timeout(mut self, time: impl IntoDuration) -> Self {
        self.timeout = time.into_duration();
        self
    }

    /// Goes with every file that is written, such as `x-amz-storage-class` or
    /// `x-amz-server-side-encryption`.
    pub fn header(mut self, name: impl Into<String>, value: impl Into<String>) -> Self {
        self.headers.push((name.into().to_ascii_lowercase(), value.into()));
        self
    }
}

impl fmt::Debug for S3 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "S3({}, {})", self.address, self.bucket)
    }
}
