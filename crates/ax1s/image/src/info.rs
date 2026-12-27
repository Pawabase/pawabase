//! What a file is, without opening it.

use crate::picture::on_its_side;
use crate::{
    Format, Limits,
    open::{decoder, unreadable},
};
use ::image::{
    AnimationDecoder, ImageDecoder,
    codecs::{gif::GifDecoder, webp::WebPDecoder},
};
use ax1s_core::Result;
use std::io::Cursor;

/// What a file is. It is read from the start of the file, not from its name, and the pixels stay
/// packed, so it takes no time.
///
/// ```
/// use ax1s_image::{Format, Image, Info};
/// # let bytes = Image::blank(90, 60, "#ff8800".parse()?).jpeg(90)?;
/// let info = Info::read(&bytes)?;
/// assert_eq!((info.width, info.height), (90, 60));
/// assert_eq!(info.format, Some(Format::Jpeg));
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Info {
    /// What it is, when it is something that can be written too. A BMP, TIFF or ICO can only be
    /// read.
    pub format: Option<Format>,
    /// How wide it is when it stands upright.
    pub width: u32,
    /// How high it is when it stands upright.
    pub height: u32,
    /// It is a GIF or WebP with more than one picture.
    pub moving: bool,
}

impl Info {
    /// Reads it. The error is for the person who sent the file.
    pub fn read(bytes: &[u8]) -> Result<Self> {
        Self::within(bytes, &Limits::default())
    }

    pub(crate) fn within(bytes: &[u8], limits: &Limits) -> Result<Self> {
        let (mut decoder, format) = decoder(bytes, limits)?;
        let (w, h) = decoder.dimensions();
        let turn = decoder.orientation().map_err(unreadable)?;
        let (width, height) = if on_its_side(turn) { (h, w) } else { (w, h) };
        let format = Format::of(format);
        let moving = match format {
            Some(Format::Gif) => {
                // The second is looked for, and nothing after it.
                GifDecoder::new(Cursor::new(bytes))
                    .is_ok_and(|gif| gif.into_frames().take(2).count() > 1)
            }
            Some(Format::Webp) => {
                WebPDecoder::new(Cursor::new(bytes)).is_ok_and(|webp| webp.has_animation())
            }
            _ => false,
        };
        Ok(Self { format, width, height, moving })
    }
}
