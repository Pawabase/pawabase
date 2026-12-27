//! Opens a picture, changes it and writes it again. Slow and hungry, so it runs on a thread for
//! blocking work.

use crate::engine::{Error, Result};
use ax1s_http::Status;
use ax1s_image::{Focus, Image, Limits};

use crate::files::pictures::{
    MOST_AVIF, MOST_BYTES, MOST_PIXELS,
    transform::{Fit, Format, Transform},
};

/// The answer for a file that says it is a picture and cannot be opened.
pub(crate) fn unreadable() -> Error {
    Error::new(Status::UNPROCESSABLE_ENTITY, "unreadable_picture", "The picture could not be read.")
}

/// The answer for a picture above the limits.
pub(crate) fn too_big() -> Error {
    Error::new(
        Status::UNPROCESSABLE_ENTITY,
        "picture_too_large",
        "The picture is too large to be changed: 25 MB and 40 million \
         pixels are the most.",
    )
}

/// Opens a picture, turns and resizes it, and writes it in the new format.
///
/// Its size is read before its pixels, so a tiny file that claims to be a huge picture is
/// refused without opening it.
pub(crate) fn render(bytes: &[u8], wish: &Transform, format: Format) -> Result<Vec<u8>> {
    let limits = Limits::default().bytes(MOST_BYTES as usize).pixels(MOST_PIXELS);
    let picture = Image::open_within(bytes, &limits).map_err(|error| match error.code_str() {
        "picture_too_large" => too_big(),
        _ => unreadable(),
    })?;
    let picture = picture.rotate(wish.rotate as i32);
    let (w, h) = wish.size(picture.width(), picture.height());
    let picture = if wish.fit == Fit::Cover && wish.width.is_some() && wish.height.is_some() {
        picture.cover(w, h, Focus::Middle)
    } else if picture.size() != (w, h) {
        picture.stretch(w, h)
    } else {
        picture
    };
    if format == Format::Avif && u64::from(w) * u64::from(h) > MOST_AVIF {
        return Err(Error::invalid(
            "A picture this large is not written as AVIF. Ask for a smaller \
             one, or for webp.",
        ));
    }
    match format {
        Format::Webp => picture.webp(wish.quality),
        Format::Avif => picture.avif(wish.quality),
        Format::Png => picture.png(),
        // JPEG has nothing to see through: what was clear becomes white
        Format::Jpeg | Format::Auto => picture.jpeg(wish.quality),
    }
    .map_err(Error::internal)
}

/// A format's media type and file ending.
pub(crate) fn media_type_of(format: Format) -> (&'static str, &'static str) {
    match format {
        Format::Webp => ("image/webp", "webp"),
        Format::Avif => ("image/avif", "avif"),
        Format::Png => ("image/png", "png"),
        Format::Jpeg | Format::Auto => ("image/jpeg", "jpg"),
    }
}
