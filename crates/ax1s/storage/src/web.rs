//! Files as answers of `ax1s-http`, and links that the app answers itself.

use crate::{
    Backend, File, Info, Storage,
    backend::{Ask, To},
    link::attachment,
};
use ax1s_core::{ByteRange, Error, IntoDuration, OrError, Result};
use ax1s_http::{
    Body, FromParts, HeaderValue, IntoResponse, Method, Parts, Request, Response, Routes, Status,
    get, header, put,
};
use std::time::Duration;

/// How a browser asks for a file: all or a part of it, and which one it has already. An argument
/// of a route, for [`Storage::serve`].
#[derive(Debug, Clone, Default)]
pub struct Want {
    head: bool,
    range: Option<ByteRange>,
    /// For this one only. Of another, all is wanted.
    range_of: Option<String>,
    has: Option<String>,
}

impl FromParts for Want {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        Ok(Self::of(&parts.method, &parts.headers))
    }
}

impl Want {
    fn of(method: &Method, headers: &ax1s_http::HeaderMap) -> Self {
        let text = |name| headers.get(name).and_then(|value| value.to_str().ok());
        Self {
            head: method == Method::HEAD,
            range: text(header::RANGE).and_then(ByteRange::parse),
            range_of: text(header::IF_RANGE).map(Into::into),
            has: text(header::IF_NONE_MATCH).map(Into::into),
        }
    }

    fn has(&self, etag: &str) -> bool {
        self.has.as_deref().is_some_and(|has| {
            has.split(',').any(|one| matches!(plain(one), one if one == "*" || one == etag))
        })
    }
}

/// An etag as it stands in a header, without what is around it.
fn plain(etag: &str) -> &str {
    etag.trim().trim_start_matches("W/").trim_matches('"')
}

/// A file as an answer. See [`Storage::serve`].
#[derive(Debug)]
pub struct Served {
    what: What,
    download: Option<String>,
    cache: Option<String>,
    trusted: bool,
}

#[derive(Debug)]
enum What {
    File(Box<File>),
    Head(Box<Info>),
    Same(String),
    /// It is only this long.
    Shorter(u64),
}

impl Storage {
    /// Answers with a file: all of it, the part that a player asks for, or that the browser has it
    /// already.
    ///
    /// ```
    /// use ax1s_http::{Result, get};
    /// use ax1s_storage::{Served, Storage, Want};
    ///
    /// #[get("/files/{*name}")]
    /// async fn file(name: String, want: Want, files: Storage) -> Result<Served> {
    ///     files.serve(name, &want).await
    /// }
    /// ```
    ///
    /// Pages and drawings that people uploaded could run scripts as if they were yours. They are
    /// saved and not shown, and can do nothing when they are shown after all.
    pub async fn serve(&self, name: impl AsRef<str>, want: &Want) -> Result<Served> {
        let name = self.full(name.as_ref())?;
        serve(&*self.backend, &name, want).await
    }

    /// Answers the links that [`Storage::links`] makes. Put it where you said they are:
    ///
    /// ```no_run
    /// use ax1s_http::{Axis, options};
    /// use ax1s_storage::Storage;
    ///
    /// # let key = "a text of at least 32 letters that nobody knows";
    /// let files = Storage::local("./files")?.links("https://example.com/files", key)?;
    /// let app = Axis::new(options! {
    ///     groups: { "/files": files.routes() },
    ///     share: [files],
    /// });
    /// # ax1s_core::Result::<()>::Ok(())
    /// ```
    pub fn routes(&self) -> Routes {
        let (read, write) = (self.clone(), self.clone());
        let read = move |req: Request| {
            let files = read.clone();
            async move { files.answer(req).await }
        };
        let write = move |req: Request| {
            let files = write.clone();
            async move { files.take(req).await }
        };
        get("/{*name}", read).and(put("/{*name}", write))
    }

    fn opened(&self, req: &Request) -> Result<crate::backend::Sign> {
        let links = self.links.as_ref().or_not_found("This storage makes no links.")?;
        let query = req.uri().query().unwrap_or_default();
        let signed = query.split('&').find_map(|pair| pair.strip_prefix("signed="));
        let sign = links.open(req.uri().path(), signed.unwrap_or_default())?;
        if !sign.name.starts_with(&*self.prefix) {
            return Err(crate::backend::missing());
        }
        Ok(sign)
    }

    async fn answer(&self, req: Request) -> Result<Served> {
        let sign = self.opened(&req)?;
        let To::Read { download, content_type } = sign.to else {
            return Err(Error::forbidden("This link is for writing.").code("bad_link"));
        };
        let want = Want::of(req.method(), req.headers());
        drop(req);
        let mut served = serve(&*self.backend, &sign.name, &want).await?;
        served.download = download;
        if content_type.is_some() {
            match &mut served.what {
                What::File(file) => file.info.content_type = content_type,
                What::Head(info) => info.content_type = content_type,
                What::Same(_) | What::Shorter(_) => {}
            }
        }
        Ok(served)
    }

    async fn take(&self, req: Request) -> Result<Response> {
        /// All of a part is in memory.
        const MOST: u64 = 64 << 20;
        let sign = self.opened(&req)?;
        let body = req.into_body();
        let all = async |body: Body, size: u64| {
            if size > MOST {
                return Err(Error::too_large("A part can have 64 MB here."));
            }
            let bytes = body.limit(size as usize).bytes(size as usize).await?;
            if bytes.len() as u64 != size {
                return Err(Error::invalid("This is not as long as was said."));
            }
            Ok(bytes)
        };
        let etag = match sign.to {
            To::Read { .. } => {
                return Err(Error::forbidden("This link is for reading.").code("bad_link"));
            }
            To::Write { size, how } => {
                let bytes = all(body, size).await?;
                self.backend.put(&sign.name, bytes, &how).await?.etag
            }
            To::Part { id, number, size } => {
                let bytes = all(body, size).await?;
                self.backend.part(&sign.name, &id, number, bytes).await?.etag
            }
        };
        let mut answer = Status::OK.into_response();
        set(&mut answer, header::ETAG, format!("\"{etag}\""));
        Ok(answer)
    }
}

async fn serve(files: &dyn Backend, name: &str, want: &Want) -> Result<Served> {
    let done = |what| Ok(Served { what, download: None, cache: None, trusted: false });
    let range_of = want.range_of.as_ref().filter(|_| want.range.is_some());
    // One etag is asked for together with the file. Everything else has to be known before.
    let many = want.has.as_ref().is_some_and(|has| has.contains(',') || has.contains('*'));
    let mut ask = Ask { range: want.range, ..Ask::default() };
    if want.head || range_of.is_some() || many {
        let info = files.info(name).await?;
        if want.has(&info.etag) {
            return done(What::Same(info.etag));
        }
        if want.head {
            return done(What::Head(Box::new(info)));
        }
        if range_of.is_some_and(|etag| plain(etag) != info.etag) {
            ask.range = None;
        }
    } else {
        ask.unless = want.has.as_deref().map(|etag| plain(etag).to_owned());
    }
    match files.read(name, &ask).await {
        Ok(file) => done(What::File(Box::new(file))),
        Err(error) if error.code_str() == "not_modified" => {
            done(What::Same(ask.unless.unwrap_or_default()))
        }
        Err(error) if error.code_str() == "bad_range" => {
            done(What::Shorter(files.info(name).await?.size))
        }
        Err(error) => Err(error),
    }
}

impl Served {
    /// The browser saves it under this name, and does not show it.
    pub fn download(mut self, name: impl Into<String>) -> Self {
        self.download = Some(name.into());
        self
    }

    /// How long browsers, and the servers in between, may keep it. Without this it is what was
    /// said when the file was written, or else they ask each time whether it changed.
    #[track_caller]
    pub fn cache(mut self, time: impl IntoDuration) -> Self {
        let time: Duration = time.into_duration();
        self.cache = Some(format!("public, max-age={}", time.as_secs()));
        self
    }

    /// Shows pages and drawings as well. Only for files that you wrote yourself.
    pub fn trusted(mut self) -> Self {
        self.trusted = true;
        self
    }
}

/// Whether a browser could run what is in it.
fn can_run(content_type: &str) -> bool {
    let kind = content_type.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
    kind.ends_with("html") || kind.ends_with("xml") || kind.ends_with("xsl") || kind.is_empty()
}

impl IntoResponse for Served {
    fn into_response(self) -> Response {
        let (status, body, info, length) = match self.what {
            What::Same(etag) => {
                let mut answer = Status::NOT_MODIFIED.into_response();
                set(&mut answer, header::ETAG, format!("\"{etag}\""));
                set(&mut answer, header::CACHE_CONTROL, self.cache.unwrap_or("no-cache".into()));
                return answer;
            }
            What::Shorter(size) => {
                let mut answer = crate::backend::bad_range().into_response();
                *answer.status_mut() = Status::RANGE_NOT_SATISFIABLE;
                set(&mut answer, header::CONTENT_RANGE, format!("bytes */{size}"));
                return answer;
            }
            What::Head(info) => (Status::OK, Body::empty(), *info, None),
            What::File(file) => {
                let (info, range) = (file.info.clone(), file.range.clone());
                let part = (range.end - range.start < info.size).then_some(range);
                let status = if part.is_some() { Status::PARTIAL_CONTENT } else { Status::OK };
                (status, Body::stream(*file), info, part)
            }
        };
        let mut answer = Response::new(body);
        *answer.status_mut() = status;
        let size = length.as_ref().map_or(info.size, |range| range.end - range.start);
        if let Some(range) = length {
            let range = format!("bytes {}-{}/{}", range.start, range.end - 1, info.size);
            set(&mut answer, header::CONTENT_RANGE, range);
        }
        let kind = info.content_type.unwrap_or("application/octet-stream".into());
        let caged = !self.trusted && can_run(&kind);
        let short = info.name.rsplit('/').next().unwrap_or(&info.name);
        if let Some(name) = self.download.as_deref().or(caged.then_some(short)) {
            set(&mut answer, header::CONTENT_DISPOSITION, attachment(name));
        }
        if caged {
            let rules = "default-src 'none'; style-src 'unsafe-inline'; sandbox";
            set(&mut answer, header::CONTENT_SECURITY_POLICY, rules.into());
        }
        let cache = self.cache.or(info.cache_control).unwrap_or("no-cache".into());
        for (name, value) in [
            (header::CONTENT_TYPE, kind),
            (header::CONTENT_LENGTH, size.to_string()),
            (header::ETAG, format!("\"{}\"", info.etag)),
            (header::CACHE_CONTROL, cache),
            (header::ACCEPT_RANGES, "bytes".into()),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff".into()),
        ] {
            set(&mut answer, name, value);
        }
        answer
    }
}

fn set(answer: &mut Response, name: header::HeaderName, value: String) {
    // What cannot stand in a header was refused when the file was written.
    if let Ok(value) = HeaderValue::from_str(&value) {
        answer.headers_mut().insert(name, value);
    }
}
