//! Files in S3, and in everything that speaks its language.

mod backend;
mod keys;
mod parts;
mod read;
mod send;
mod settings;
mod sign;
mod xml;

pub use keys::Credentials;
pub use settings::S3;

use ax1s_core::{Error, Result};
use keys::Keys;
use std::{sync::Arc, time::Duration};

/// A bucket that is ready to be used. A clone is the same.
#[derive(Clone)]
pub(crate) struct Bucket(Arc<Inner>);

pub(crate) struct Inner {
    client: reqwest::Client,
    /// `https://files.s3.eu-west-1.amazonaws.com`
    address: String,
    /// The same without `https://`, as it is signed.
    host: String,
    /// `/files` when the bucket is not in the host.
    path: String,
    bucket: String,
    region: String,
    keys: Keys,
    tries: u32,
    timeout: Duration,
    headers: Vec<(String, String)>,
    /// Google cannot remove several at once.
    remove_one_by_one: bool,
}

impl Bucket {
    pub fn new(s3: S3) -> Result<Self> {
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(5))
            .pool_idle_timeout(Duration::from_secs(60))
            .redirect(reqwest::redirect::Policy::none())
            .user_agent("ax1s-storage");
        let S3 { bucket, region, address, in_host, keys, tries, timeout, headers, .. } = s3;
        let bad = |why: &str| Error::internal(format!("{why}: {address:?}, {bucket:?}."));
        let url = reqwest::Url::parse(&address).map_err(|_| bad("This is no address"))?;
        let host = url.host_str().ok_or_else(|| bad("This is no address"))?;
        if !matches!(url.scheme(), "http" | "https") {
            return Err(bad("The address has to begin with https://"));
        }
        let near = matches!(host, "localhost" | "127.0.0.1" | "[::1]");
        if url.scheme() != "https" && !near && !s3.plain {
            return Err(bad("The address has to begin with https://"));
        }
        let good = |byte: u8| byte.is_ascii_alphanumeric() || b".-_".contains(&byte);
        if bucket.is_empty() || !bucket.bytes().all(good) {
            return Err(bad("A bucket has another kind of name"));
        }
        // A dot in the name of the bucket does not fit the certificate.
        let in_host = in_host && !bucket.contains('.');
        let mut host = if in_host { format!("{bucket}.{host}") } else { host.into() };
        if let Some(port) = url.port() {
            host = format!("{host}:{port}");
        }
        let base = url.path().trim_end_matches('/');
        let path = if in_host { base.into() } else { format!("{base}/{bucket}") };
        Ok(Self(Arc::new(Inner {
            client: client.build()?,
            address: format!("{}://{host}", url.scheme()),
            host,
            path,
            bucket,
            region,
            keys: match keys {
                Some(keys) => keys,
                None => Keys::env()?,
            },
            tries,
            timeout,
            headers,
            remove_one_by_one: s3.remove_one_by_one,
        })))
    }
}
