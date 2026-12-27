//! What a storage has to do, in the words of S3.

use super::{
    Bucket,
    read::{describe, info, name_in, plain_etag, when},
    send::Call,
    sign::Asked,
    xml::{Done, Listed, Removed, remove},
};
use crate::{
    Backend, File, How, Info, Page, Part, Unfinished,
    backend::{Answer, Ask, Listing, Sign, Signed, To, exists},
    link::{attachment, write_headers},
};
use ax1s_core::{Error, Kind, Result};
use base64::{Engine, engine::general_purpose::STANDARD};
use bytes::Bytes;
use chrono::Utc;
use futures_util::{StreamExt, TryStreamExt, stream};
use md5::{Digest, Md5};
use reqwest::Method;

/// What S3 copies at once.
const COPY: u64 = 5 << 30;

pub(super) fn conditions(call: Call, how: &How) -> Call {
    call.maybe("if-none-match", how.only_new.then(|| "*".into()))
        .maybe("if-match", how.only_if.as_ref().map(|etag| format!("\"{etag}\"")))
}

/// Whether an earlier try may have done it, although its answer never came.
pub(super) fn tried_before(error: &Error) -> bool {
    error.details_ref().is_some_and(|details| details["tries"].as_u64() > Some(1))
}

impl Bucket {
    async fn write(&self, name: &str, bytes: Bytes, how: &How) -> Result<Info> {
        let size = bytes.len() as u64;
        let mut call = conditions(describe(Call::new(Method::PUT, name).body(bytes), how), how);
        call.headers.extend(self.0.headers.iter().cloned());
        let answered = match self.0.send(&call).await {
            Ok(answered) => answered,
            // It is there, or changed: maybe that was us.
            Err(error) if error.kind() == Kind::Conflict && tried_before(&error) => {
                let there = self.about(name).await?;
                return if there.sha256.is_some() && there.sha256 == how.sha256 {
                    Ok(there)
                } else {
                    Err(error)
                };
            }
            Err(error) => return Err(error),
        };
        let etag = info(name, answered.response.headers(), None).etag;
        Ok(Info::new(name, size, etag).with(how))
    }

    pub(super) async fn about(&self, name: &str) -> Result<Info> {
        let answered = self.0.send(&Call::new(Method::HEAD, name)).await?;
        Ok(info(name, answered.response.headers(), None))
    }

    async fn page(&self, listing: &Listing) -> Result<Page> {
        let mut call = Call::new(Method::GET, "")
            .query("list-type", "2")
            .query("encoding-type", "url")
            .query("max-keys", listing.limit.to_string());
        if !listing.prefix.is_empty() {
            call = call.query("prefix", &listing.prefix);
        }
        if listing.folders {
            call = call.query("delimiter", "/");
        }
        if let Some(after) = &listing.after {
            call = call.query("continuation-token", after);
        }
        let (listed, _): (Listed, _) = self.0.ask(&call).await?;
        let encoded = listed.encoding_type.is_some();
        let files = listed.contents.into_iter().map(|content| {
            let name = name_in(content.key, encoded);
            let mut info = Info::new(name, content.size, plain_etag(&content.etag));
            if let Some(time) = content.last_modified.as_deref().and_then(when) {
                info.modified = time;
            }
            info
        });
        let folders = listed.common_prefixes.into_iter().map(|one| name_in(one.prefix, encoded));
        Ok(Page {
            // Others make empty files to show folders.
            files: files.filter(|info| !info.name.ends_with('/')).collect(),
            folders: folders.collect(),
            next: listed.next_continuation_token.filter(|_| listed.is_truncated),
        })
    }

    async fn drop_all(&self, names: &[String]) -> Result {
        if names.len() == 1 || self.0.remove_one_by_one {
            let each = stream::iter(names).map(Ok).try_for_each_concurrent(16, async |name| {
                match self.0.send(&Call::new(Method::DELETE, name)).await {
                    Err(error) if error.kind() != Kind::NotFound => Err(error),
                    _ => Ok(()),
                }
            });
            return each.await;
        }
        let body = remove(names);
        let call = Call::new(Method::POST, "")
            .query("delete", "")
            .header("content-md5", STANDARD.encode(Md5::digest(&body)))
            .header("content-type", "application/xml")
            .body(body);
        let (removed, _): (Removed, _) = self.0.ask(&call).await?;
        match removed.errors.first() {
            None => Ok(()),
            Some(one) => Err(Error::unavailable("Not all files could be removed.").because(
                format!("{} of them: {} {}", removed.errors.len(), one.code, one.message),
            )),
        }
    }

    async fn duplicate(&self, from: &str, to: &str, only_new: bool) -> Result {
        let how = How { only_new, ..How::default() };
        // Not every storage looks at this when it copies.
        if only_new {
            match self.about(to).await {
                Ok(_) => return Err(exists()),
                Err(error) if error.kind() == Kind::NotFound => {}
                Err(error) => return Err(error),
            }
        }
        let source = format!("/{}/{}", self.0.bucket, crate::links::encode_path(from));
        let mut call = Call::new(Method::PUT, to).header("x-amz-copy-source", &source);
        call.headers.extend(self.0.headers.iter().cloned());
        let error = match self.0.ask::<Done>(&conditions(call, &how)).await {
            Ok(_) => return Ok(()),
            Err(error) => error,
        };
        let there = self.about(from).await?;
        if there.size > COPY {
            return self.copy_in_parts(there, &source, to, &how).await;
        }
        if error.kind() == Kind::Conflict && tried_before(&error) {
            let new = self.about(to).await?;
            if new.sha256.is_some() && new.sha256 == there.sha256 {
                return Ok(());
            }
        }
        Err(error)
    }

    async fn signed(&self, sign: &Sign) -> Result<Signed> {
        let keys = self.0.keys.get().await?;
        let mut headers = vec![("host".to_owned(), self.0.host.clone())];
        let (mut query, mut to_send) = (Vec::new(), Vec::new());
        let method = match &sign.to {
            To::Read { download, content_type } => {
                if let Some(name) = download {
                    query.push(("response-content-disposition".to_owned(), attachment(name)));
                }
                if let Some(kind) = content_type {
                    query.push(("response-content-type".to_owned(), kind.clone()));
                }
                "GET"
            }
            To::Write { size, how } => {
                to_send.extend(write_headers(how));
                let described = describe(Call::new(Method::PUT, ""), how).headers;
                to_send.extend(described.into_iter().filter(|(name, _)| name.starts_with("x-")));
                to_send.extend(self.0.headers.iter().cloned());
                // Browsers send this themselves, and it has to be right.
                headers.push(("content-length".to_owned(), size.to_string()));
                "PUT"
            }
            To::Part { id, number, size } => {
                query.push(("partNumber".to_owned(), number.to_string()));
                query.push(("uploadId".to_owned(), id.clone()));
                headers.push(("content-length".to_owned(), size.to_string()));
                "PUT"
            }
        };
        headers.extend(to_send.iter().cloned());
        let path = self.0.path_of(&sign.name);
        let asked = Asked { method, path: &path, query, headers, region: &self.0.region };
        let link = asked.link(Utc::now(), sign.time.as_secs(), &keys);
        let url = format!("{}{path}?{link}", self.0.address);
        Ok(Signed { url, headers: to_send.into_iter().collect() })
    }
}

impl Backend for Bucket {
    fn put<'a>(&'a self, name: &'a str, bytes: Bytes, how: &'a How) -> Answer<'a, Info> {
        Box::pin(self.write(name, bytes, how))
    }

    fn read<'a>(&'a self, name: &'a str, ask: &'a Ask) -> Answer<'a, File> {
        Box::pin(self.open(name, ask))
    }

    fn info<'a>(&'a self, name: &'a str) -> Answer<'a, Info> {
        Box::pin(self.about(name))
    }

    fn remove<'a>(&'a self, names: &'a [String]) -> Answer<'a> {
        Box::pin(self.drop_all(names))
    }

    fn copy<'a>(&'a self, from: &'a str, to: &'a str, only_new: bool) -> Answer<'a> {
        Box::pin(self.duplicate(from, to, only_new))
    }

    fn list<'a>(&'a self, listing: &'a Listing) -> Answer<'a, Page> {
        Box::pin(self.page(listing))
    }

    fn start<'a>(&'a self, name: &'a str, how: &'a How, _: u64) -> Answer<'a, String> {
        Box::pin(self.begin(name, how))
    }

    fn part<'a>(&'a self, name: &'a str, id: &'a str, number: u32, b: Bytes) -> Answer<'a, Part> {
        Box::pin(self.one_part(name, id, number, b))
    }

    fn parts<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a, Vec<Part>> {
        Box::pin(self.all_parts(name, id))
    }

    fn finish<'a>(
        &'a self,
        name: &'a str,
        id: &'a str,
        parts: &'a [Part],
        how: &'a How,
    ) -> Answer<'a, Info> {
        Box::pin(self.complete(name, id, parts, how))
    }

    fn cancel<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a> {
        Box::pin(self.abort(name, id))
    }

    fn unfinished<'a>(&'a self, prefix: &'a str) -> Answer<'a, Vec<Unfinished>> {
        Box::pin(self.uploads(prefix))
    }

    fn sign<'a>(&'a self, sign: &'a Sign) -> Answer<'a, Option<Signed>> {
        Box::pin(async move { self.signed(sign).await.map(Some) })
    }
}
