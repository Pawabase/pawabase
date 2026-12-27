//! Forms with files in them, as a web page sends them.

use crate::{Body, Error, FromRequest, Request, RequestExt, Result, Stopped};
use ax1s_core::IntoSize;
use bytes::{Bytes, BytesMut};
use futures_util::{Stream, StreamExt};

/// A form with files in it, read a part at a time and never held as a whole.
///
/// ```
/// use ax1s_http::{Multipart, Result, post};
///
/// #[post("/photos")]
/// async fn upload(mut form: Multipart) -> Result<String> {
///     while let Some(mut part) = form.next().await? {
///         if part.name() == "photo" {
///             let mut size = 0;
///             while let Some(piece) = part.next().await? {
///                 size += piece.len();
///             }
///             return Ok(format!("{size} bytes"));
///         }
///     }
///     Ok("No photo.".into())
/// }
/// ```
///
/// All of it together counts for the route's `max_body`.
#[derive(Debug)]
pub struct Multipart(multer::Multipart<'static>);

impl Multipart {
    /// The next part, or nothing at the end. What was not read of the one before is passed over.
    pub async fn next(&mut self) -> Result<Option<Part>> {
        Ok(self.0.next_field().await.map_err(wrong)?.map(Part))
    }
}

impl FromRequest for Multipart {
    async fn from_request(req: Request) -> Result<Self> {
        let kind = req.header("content-type").unwrap_or_default();
        let boundary = multer::parse_boundary(kind).map_err(|_| {
            Error::invalid("Send a form, with content-type: multipart/form-data.")
                .code("not_a_form")
                .with_status(415)
        })?;
        Ok(Self(multer::Multipart::new(Body::pieces(req.into_body()), boundary)))
    }
}

/// One part of a [`Multipart`]: a file, or a field.
#[derive(Debug)]
pub struct Part(multer::Field<'static>);

impl Part {
    /// The name of the field. Empty when it has none.
    pub fn name(&self) -> &str {
        self.0.name().unwrap_or_default()
    }

    /// What the file is called where it comes from. Never use it as a path.
    pub fn file_name(&self) -> Option<&str> {
        self.0.file_name()
    }

    /// The type the sender says it has.
    pub fn content_type(&self) -> Option<&str> {
        self.0.content_type().map(AsRef::as_ref)
    }

    /// The next piece, or nothing at the end.
    pub async fn next(&mut self) -> Result<Option<Bytes>> {
        self.0.chunk().await.map_err(wrong)
    }

    /// The rest of it as a [`Stream`], for what wants one.
    pub fn pieces(self) -> impl Stream<Item = Result<Bytes, Stopped>> + Send + Unpin + 'static {
        self.0.map(|piece| piece.map_err(|error| Stopped(wrong(error))))
    }

    /// All of it, if it is not more than this: `part.bytes("1mb").await?`.
    pub async fn bytes(mut self, most: impl IntoSize) -> Result<Bytes> {
        let most = most.into_size();
        let mut all = BytesMut::new();
        while let Some(piece) = self.next().await? {
            if all.len() + piece.len() > most {
                return Err(crate::body::too_large());
            }
            all.extend_from_slice(&piece);
        }
        Ok(all.freeze())
    }

    /// The same as text.
    pub async fn text(self, most: impl IntoSize) -> Result<String> {
        let bytes = self.bytes(most).await?;
        String::from_utf8(bytes.into())
            .map_err(|_| Error::invalid("This part of the form has to be text in UTF-8."))
    }
}

fn wrong(error: multer::Error) -> Error {
    // What the body said, such as that it is too large, says more than the form can.
    if let multer::Error::StreamReadFailed(cause) = error {
        return match cause.downcast::<Stopped>() {
            Ok(stopped) => stopped.0,
            Err(_) => Error::invalid("The request ended too early."),
        };
    }
    Error::invalid(format!("The form is not right: {error}.")).code("invalid_form")
}
