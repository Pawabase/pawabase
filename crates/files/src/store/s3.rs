//! A store in S3, or in anything that speaks like it (Cloudflare R2, Garage, Ceph and others).

use std::{path::Path, time::Duration};

use anyhow::{Context, Result, anyhow, bail};
use chrono::Utc;
use futures::StreamExt;
use kernel::settings::Storage;
use reqwest::{Body, Client, Method, Response, StatusCode, Url};
use tokio_util::io::ReaderStream;

use crate::store::{
    Direct, Store, Stream,
    signature::{CanonicalRequest, EMPTY_BODY_SHA256, Keys},
};

/// How often a request is sent before giving up. Only when the store is busy or cannot be
/// reached.
const TRIES: u32 = 3;

/// A bucket in S3, and how to reach it.
pub struct S3Store {
    http: Client,
    keys: Keys,
    /// `https://host`, without a path.
    origin: String,
    host: String,
    /// What stands before a blob's name in an address, slashes included.
    before: String,
    bucket: String,
    bucket_in_path: bool,
}

impl S3Store {
    /// Reads the settings. Nothing is sent yet.
    pub fn open(settings: &Storage) -> Result<Self> {
        let bucket = settings.bucket.clone().context("S3_BUCKET is not set")?;
        let (Some(access), Some(secret)) =
            (settings.access_key.clone(), settings.secret_key.clone())
        else {
            bail!("S3_BUCKET is set: S3_ACCESS_KEY and S3_SECRET_KEY are needed too")
        };
        // an address of one's own names the bucket in its path, which every S3-compatible store
        // understands
        let address = settings
            .endpoint
            .clone()
            .unwrap_or_else(|| format!("https://{bucket}.s3.{}.amazonaws.com", settings.region));
        let bucket_in_path = settings.endpoint.is_some();
        let url = Url::parse(&address).with_context(|| format!("S3_ENDPOINT, {address}"))?;
        let host = url.host_str().context("S3_ENDPOINT has no host")?;
        let host = url
            .port()
            .map_or(host.to_owned(), |port| format!("{host}:{port}"));
        let prefix = settings.prefix.trim_matches('/');
        Ok(Self {
            http: Client::builder()
                .use_rustls_tls()
                .connect_timeout(Duration::from_secs(10))
                .read_timeout(Duration::from_secs(60))
                .redirect(reqwest::redirect::Policy::none())
                .build()?,
            keys: Keys {
                access,
                secret,
                region: settings.region.clone(),
            },
            origin: format!("{}://{host}", url.scheme()),
            host,
            before: format!(
                "{}{}{}/",
                url.path().trim_end_matches('/'),
                if bucket_in_path {
                    format!("/{}", crate::objects::names::encode_path(&bucket))
                } else {
                    String::new()
                },
                if prefix.is_empty() {
                    String::new()
                } else {
                    format!("/{}", crate::objects::names::encode_path(prefix))
                }
            ),
            bucket,
            bucket_in_path,
        })
    }

    /// The path of a blob in an address.
    pub(crate) fn path(&self, blob: &str) -> String {
        format!("{}{blob}", self.before)
    }

    /// Signs and sends a request, again if the store is busy. A file is opened anew each time,
    /// so a second try sends all of it.
    pub(crate) async fn send(
        &self,
        method: Method,
        blob: &str,
        headers: &[(&str, String)],
        body: Option<(&Path, &str)>,
    ) -> Result<Response> {
        let path = self.path(blob);
        let mut tried = 0;
        loop {
            tried += 1;
            let asked = CanonicalRequest {
                method: method.as_str(),
                host: &self.host,
                path: &path,
                query: vec![],
                headers: headers
                    .iter()
                    .map(|(k, v)| (k.to_string(), v.clone()))
                    .collect(),
            };
            let mut request = self
                .http
                .request(method.clone(), format!("{}{path}", self.origin));
            for (name, value) in self.keys.sign(
                &asked,
                body.map_or(EMPTY_BODY_SHA256, |(_, sha256)| sha256),
                Utc::now(),
            ) {
                request = request.header(name, value);
            }
            if let Some((file, _)) = body {
                request = request.body(Body::wrap_stream(ReaderStream::with_capacity(
                    tokio::fs::File::open(file).await?,
                    64 << 10,
                )));
            }
            let again = match request.send().await {
                Ok(response)
                    if response.status().is_server_error()
                        || response.status() == StatusCode::TOO_MANY_REQUESTS =>
                {
                    anyhow!("the store answered {}", response.status())
                }
                Ok(response) => return Ok(response),
                Err(error) => anyhow!(error).context("the store could not be reached"),
            };
            if tried >= TRIES {
                return Err(again);
            }
            tokio::time::sleep(Duration::from_millis(200 << tried)).await;
        }
    }
}

/// What the store said when it did not do as asked.
async fn unexpected_answer(response: Response) -> anyhow::Error {
    let status = response.status();
    let text = response.text().await.unwrap_or_default();
    anyhow!(
        "the store answered {status}: {}",
        text.chars().take(300).collect::<String>()
    )
}

#[async_trait::async_trait]
impl Store for S3Store {
    async fn put(&self, blob: &str, from: &Path, size: u64, sha256: &str) -> Result<()> {
        // S3 checks the bytes against the sha256 that is signed, and shows a file only once all
        // of it is there
        let response = self
            .send(
                Method::PUT,
                blob,
                &[("content-length", size.to_string())],
                Some((from, sha256)),
            )
            .await?;
        if !response.status().is_success() {
            return Err(unexpected_answer(response).await);
        }
        let _ = tokio::fs::remove_file(from).await;
        Ok(())
    }

    async fn get(&self, blob: &str, first: u64, last: u64) -> Result<Option<Stream>> {
        let response = self
            .send(
                Method::GET,
                blob,
                &[("range", format!("bytes={first}-{last}"))],
                None,
            )
            .await?;
        match response.status() {
            // a whole file is a fine answer only when that was asked for
            StatusCode::PARTIAL_CONTENT => Ok(Some(
                response
                    .bytes_stream()
                    .map(|part| part.map_err(std::io::Error::other))
                    .boxed(),
            )),
            StatusCode::NOT_FOUND => Ok(None),
            StatusCode::OK if response.content_length() == Some(last + 1 - first) => Ok(Some(
                response
                    .bytes_stream()
                    .map(|part| part.map_err(std::io::Error::other))
                    .boxed(),
            )),
            _ => Err(unexpected_answer(response).await),
        }
    }

    async fn size(&self, blob: &str) -> Result<Option<u64>> {
        let response = self.send(Method::HEAD, blob, &[], None).await?;
        match response.status() {
            StatusCode::NOT_FOUND => Ok(None),
            s if s.is_success() => Ok(response
                .headers()
                .get("content-length")
                .and_then(|v| v.to_str().ok()?.parse().ok())),
            _ => Err(unexpected_answer(response).await),
        }
    }

    async fn copy(&self, from: &str, to: &str) -> Result<bool> {
        let source = if self.bucket_in_path {
            self.path(from)
        } else {
            format!("/{}{}", self.bucket, self.path(from))
        };
        let response = self
            .send(Method::PUT, to, &[("x-amz-copy-source", source)], None)
            .await?;
        match response.status() {
            StatusCode::NOT_FOUND => Ok(false),
            // a copy can fail after its answer began, and then says so in there
            s if s.is_success() => {
                let text = response.text().await?;
                if text.contains("<Error>") {
                    bail!(
                        "the store could not copy: {}",
                        text.chars().take(300).collect::<String>()
                    )
                }
                Ok(true)
            }
            _ => Err(unexpected_answer(response).await),
        }
    }

    async fn delete(&self, blob: &str) -> Result<()> {
        let response = self.send(Method::DELETE, blob, &[], None).await?;
        if response.status().is_success() || response.status() == StatusCode::NOT_FOUND {
            Ok(())
        } else {
            Err(unexpected_answer(response).await)
        }
    }

    fn direct(&self, blob: &str, what: Direct<'_>, lasts: Duration) -> Option<String> {
        let path = self.path(blob);
        let (method, query, headers) = match what {
            Direct::Get {
                content_type,
                disposition,
            } => (
                "GET",
                vec![
                    (
                        "response-content-disposition".to_owned(),
                        disposition.to_owned(),
                    ),
                    ("response-content-type".to_owned(), content_type.to_owned()),
                ],
                vec![],
            ),
            Direct::Put { size, content_type } => (
                "PUT",
                vec![],
                vec![
                    ("content-length".to_owned(), size.to_string()),
                    ("content-type".to_owned(), content_type.to_owned()),
                ],
            ),
        };
        let query = self.keys.presign(
            CanonicalRequest {
                method,
                host: &self.host,
                path: &path,
                query,
                headers,
            },
            lasts.as_secs(),
            Utc::now(),
        );
        Some(format!("{}{path}?{query}", self.origin))
    }
}
