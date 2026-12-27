//! Files from a folder.

use crate::{
    Body, Error, HeaderMap, HeaderName, HeaderValue, IntoResponse, Method, Request, Response,
    Status, header,
};
use ax1s_core::ByteRange;
use bytes::Bytes;
use std::{
    fs::Metadata,
    io,
    path::{Component, Path, PathBuf},
    time::{Duration, SystemTime},
};
use tokio::{
    fs::File,
    io::{AsyncReadExt, AsyncSeekExt},
};

/// How much of a file is held in memory at once.
const PIECE: usize = 64 << 10;

/// The files of a folder, for the pages of a website.
///
/// ```no_run
/// use ax1s_http::{Axis, Folder, Request, options};
///
/// let pages = Folder::new("dist");
/// let app = Axis::new(options! {
///     fallback: async move |req: Request| pages.clone().answer(req).await,
/// });
/// ```
///
/// It answers with parts of files, and with a 304 for what the browser has already. A file with
/// `.gz` behind its name is sent in place of the plain one, to whoever takes gzip. Names that
/// begin with a dot, and whatever is outside of the folder, are not there.
#[derive(Debug, Clone)]
pub struct Folder {
    path: PathBuf,
}

impl Folder {
    /// The files in this folder and those below it.
    pub fn new(path: impl Into<PathBuf>) -> Self {
        Self { path: path.into() }
    }

    /// The file of this request, or a 404.
    pub async fn answer(&self, req: Request) -> Response {
        let (parts, _) = req.into_parts();
        let found = self.find(&parts.method, parts.uri.path(), &parts.headers).await;
        found.unwrap_or_else(|| Error::not_found("There is nothing here.").into_response())
    }

    /// The file at this path, when there is one and it is asked for with `GET` or `HEAD`.
    pub async fn find(&self, method: &Method, path: &str, headers: &HeaderMap) -> Option<Response> {
        if !matches!(*method, Method::GET | Method::HEAD) {
            return None;
        }
        let path = self.inside(path)?;
        let kind = mime_guess::from_path(&path).first_raw().unwrap_or("application/octet-stream");
        let range = headers.get(header::RANGE).and_then(|range| range.to_str().ok());
        let mut packed = path.clone().into_os_string();
        packed.push(".gz");
        let zipped = match range.is_none() && takes_gzip(headers) {
            true => open(Path::new(&packed)).await,
            false => None,
        };
        let gzip = zipped.is_some();
        let (file, about) = match zipped {
            Some(zipped) => zipped,
            None => open(&path).await?,
        };

        let size = about.len();
        let changed = about.modified().ok();
        let tag = tag(&about, changed, gzip);
        let mut answer = if has_it(headers, &tag, changed) {
            Status::NOT_MODIFIED.into_response()
        } else {
            let wanted = range.and_then(ByteRange::parse).map(|range| range.within(size));
            let (from, length) = match &wanted {
                None => (0, size),
                Some(Some(range)) => (range.start, range.end - range.start),
                Some(None) => {
                    let mut answer = Status::RANGE_NOT_SATISFIABLE.into_response();
                    put(&mut answer, header::CONTENT_RANGE, &format!("bytes */{size}"));
                    return Some(answer);
                }
            };
            let mut answer = part(file, from, length, *method == Method::HEAD).await?;
            if wanted.is_some() {
                *answer.status_mut() = Status::PARTIAL_CONTENT;
                let which = format!("bytes {from}-{}/{size}", from + length - 1);
                put(&mut answer, header::CONTENT_RANGE, &which);
            }
            let text = kind.starts_with("text/") || kind == "application/javascript";
            let ending = if text { "; charset=utf-8" } else { "" };
            put(&mut answer, header::CONTENT_TYPE, &format!("{kind}{ending}"));
            answer
        };
        put(&mut answer, header::ETAG, &tag);
        put(&mut answer, header::VARY, "accept-encoding");
        if let Some(changed) = changed {
            put(&mut answer, header::LAST_MODIFIED, &httpdate::fmt_http_date(changed));
        }
        match gzip {
            true => put(&mut answer, header::CONTENT_ENCODING, "gzip"),
            false => put(&mut answer, header::ACCEPT_RANGES, "bytes"),
        }
        Some(answer)
    }

    /// The path on disk, if it stays in the folder and shows nothing hidden.
    fn inside(&self, path: &str) -> Option<PathBuf> {
        let path = percent_encoding::percent_decode_str(path).decode_utf8().ok()?;
        let mut whole = self.path.clone();
        for part in Path::new(path.trim_start_matches('/')).components() {
            let Component::Normal(name) = part else { return None };
            let name = name.to_str()?;
            if name.starts_with('.') || name.contains(['\\', ':', '\0']) {
                return None;
            }
            whole.push(name);
        }
        Some(whole)
    }
}

/// The file, if it is one and not a folder.
async fn open(path: &Path) -> Option<(File, Metadata)> {
    let file = File::open(path).await.ok()?;
    let about = file.metadata().await.ok()?;
    about.is_file().then_some((file, about))
}

/// So many bytes from here on, or only how many they would be.
async fn part(mut file: File, from: u64, size: u64, head: bool) -> Option<Response> {
    let mut answer = Response::new(Body::empty());
    answer.headers_mut().insert(header::CONTENT_LENGTH, size.into());
    if head || size == 0 {
        return Some(answer);
    }
    if from > 0 {
        file.seek(io::SeekFrom::Start(from)).await.ok()?;
    }
    let next = async |(mut file, left): (File, u64)| {
        if left == 0 {
            return Ok::<_, io::Error>(None);
        }
        let mut piece = vec![0; PIECE.min(left as usize)];
        let read = file.read(&mut piece).await?;
        if read == 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        piece.truncate(read);
        Ok(Some((Bytes::from(piece), (file, left - read as u64))))
    };
    *answer.body_mut() = Body::stream(futures_util::stream::try_unfold((file, size), next));
    Some(answer)
}

fn put(answer: &mut Response, name: HeaderName, value: &str) {
    if let Ok(value) = HeaderValue::from_str(value) {
        answer.headers_mut().insert(name, value);
    }
}

fn tag(about: &Metadata, changed: Option<SystemTime>, gzip: bool) -> String {
    let changed = changed.and_then(|at| at.duration_since(SystemTime::UNIX_EPOCH).ok());
    let changed = changed.unwrap_or(Duration::ZERO).as_nanos();
    format!("\"{changed:x}-{:x}{}\"", about.len(), if gzip { "-gz" } else { "" })
}

fn has_it(headers: &HeaderMap, tag: &str, changed: Option<SystemTime>) -> bool {
    let said = |name: HeaderName| headers.get(name).and_then(|value| value.to_str().ok());
    if let Some(tags) = said(header::IF_NONE_MATCH) {
        return tags.split(',').any(|one| {
            let one = one.trim();
            one == "*" || one.trim_start_matches("W/") == tag
        });
    }
    let since = said(header::IF_MODIFIED_SINCE).and_then(|at| httpdate::parse_http_date(at).ok());
    // The header has no parts of a second.
    match (since, changed) {
        (Some(since), Some(changed)) => {
            changed.duration_since(since).map_or(true, |later| later < Duration::from_secs(1))
        }
        _ => false,
    }
}

fn takes_gzip(headers: &HeaderMap) -> bool {
    let all = headers.get_all(header::ACCEPT_ENCODING).iter().filter_map(|v| v.to_str().ok());
    all.flat_map(|value| value.split(',')).any(|one| {
        let (name, rest) = one.split_once(';').unwrap_or((one, ""));
        let weight = rest.trim().strip_prefix("q=").and_then(|q| q.trim().parse::<f32>().ok());
        name.trim().eq_ignore_ascii_case("gzip") && weight != Some(0.0)
    })
}
