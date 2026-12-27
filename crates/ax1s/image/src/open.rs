//! Opening what people send, without trusting it.

use crate::{
    Image,
    picture::{Frame, LONGEST, Pending},
};
use ::image::{
    AnimationDecoder, DynamicImage, ImageDecoder, ImageFormat, ImageReader,
    codecs::{gif::GifDecoder, webp::WebPDecoder},
};
use ax1s_core::{Error, IntoSize, Result};
use moxcms::{ColorProfile, DataColorSpace};
use std::{
    io::Cursor,
    panic::{AssertUnwindSafe, catch_unwind},
    sync::Arc,
    time::Duration,
};

/// What is too much. A file of a few kilobytes can say that it is a picture of gigabytes, so the
/// size is looked at before anything is unpacked.
///
/// ```
/// use ax1s_image::Limits;
/// let limits = Limits::default().bytes("10mb").pixels(20_000_000);
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Limits {
    pub(crate) bytes: usize,
    pub(crate) pixels: u64,
}

/// 50 MB, and 50 million pixels: more than most cameras make. For a moving picture, that is all
/// of its pictures together.
impl Default for Limits {
    fn default() -> Self {
        Self { bytes: 50 << 20, pixels: 50_000_000 }
    }
}

impl Limits {
    /// How large a file can be.
    #[track_caller]
    pub fn bytes(mut self, most: impl IntoSize) -> Self {
        self.bytes = most.into_size();
        self
    }

    /// How many pixels a picture can have.
    pub fn pixels(mut self, most: u64) -> Self {
        self.pixels = most;
        self
    }

    fn memory(&self) -> u64 {
        // Up to eight bytes for each, and some to work with.
        self.pixels.saturating_mul(8).saturating_add(16 << 20)
    }
}

pub(crate) fn unreadable(error: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> Error {
    Error::invalid("This is not a picture that we can read.")
        .code("unreadable_picture")
        .because(error)
}

fn too_large() -> Error {
    Error::too_large("This picture is too large.").code("picture_too_large")
}

/// Gets ready to open it, and looks at the size.
pub(crate) fn decoder<'a>(
    bytes: &'a [u8],
    limits: &Limits,
) -> Result<(impl ImageDecoder + 'a, ImageFormat)> {
    if bytes.len() > limits.bytes {
        return Err(too_large());
    }
    let reader = ImageReader::new(Cursor::new(bytes)).with_guessed_format();
    let mut reader = reader.map_err(unreadable)?;
    let format = reader.format().ok_or_else(|| unreadable("it begins like no picture"))?;
    let mut own = ::image::Limits::default();
    own.max_alloc = Some(limits.memory());
    reader.limits(own);
    let decoder = reader.into_decoder().map_err(unreadable)?;
    let (w, h) = decoder.dimensions();
    if w == 0 || h == 0 {
        return Err(unreadable("it has no pixels"));
    }
    if u64::from(w) * u64::from(h) > limits.pixels || decoder.total_bytes() > limits.memory() {
        return Err(too_large());
    }
    Ok((decoder, format))
}

/// Three bytes for each pixel, or four when something can be seen through it.
fn plain(pixels: DynamicImage) -> DynamicImage {
    if !pixels.color().has_alpha() {
        return pixels.into_rgb8().into();
    }
    let pixels = pixels.into_rgba8();
    // Many PNGs could be clear and are not.
    if pixels.as_raw().as_chunks::<4>().0.iter().all(|dot| dot[3] == 255) {
        return DynamicImage::from(pixels).into_rgb8().into();
    }
    pixels.into()
}

/// The colors of the file, when they are not the usual ones.
fn colors(icc: Option<Vec<u8>>) -> Option<Arc<ColorProfile>> {
    let icc = icc?;
    let usual = |name: &[u8]| icc.windows(name.len()).any(|part| part == name);
    if usual(b"sRGB") || usual(b"s\0R\0G\0B") {
        return None;
    }
    let profile = ColorProfile::new_from_slice(&icc).ok()?;
    (profile.color_space == DataColorSpace::Rgb).then(|| Arc::new(profile))
}

/// A mistake in a library that reads pictures is no reason to fall over.
fn calmly<T>(work: impl FnOnce() -> Result<T>) -> Result<T> {
    catch_unwind(AssertUnwindSafe(work))
        .unwrap_or_else(|_| Err(unreadable("the library that reads it panicked")))
}

impl Image {
    /// Opens a JPEG, PNG, WebP, GIF, BMP, TIFF or ICO, as long as it is not larger than
    /// [`Limits`]. What it is, is read from the file itself.
    ///
    /// Of a moving picture, this is the first. See [`Image::open_moving`].
    pub fn open(bytes: &[u8]) -> Result<Self> {
        Self::open_within(bytes, &Limits::default())
    }

    /// The same, with limits of your own.
    pub fn open_within(bytes: &[u8], limits: &Limits) -> Result<Self> {
        calmly(|| {
            let (mut decoder, _) = decoder(bytes, limits)?;
            let turn = decoder.orientation().map_err(unreadable)?;
            let colors = colors(decoder.icc_profile().ok().flatten());
            let mut pixels = plain(DynamicImage::from_decoder(decoder).map_err(unreadable)?);
            if pixels.width() > LONGEST * 4 || pixels.height() > LONGEST * 4 {
                return Err(too_large());
            }
            // So that it can be written as it is.
            if pixels.width().max(pixels.height()) > LONGEST {
                let by = f64::from(LONGEST) / f64::from(pixels.width().max(pixels.height()));
                let side = |n: u32| ((f64::from(n) * by) as u32).max(1);
                let to = (side(pixels.width()), side(pixels.height()));
                pixels = crate::fit::resize(&pixels, None, to);
            }
            let frame = Frame { pixels, shown: Duration::ZERO };
            Ok(Self::of(vec![frame], Pending { turn, colors }))
        })
    }

    /// Opens a GIF or WebP with everything that moves in it. Changes are made to all of it, and
    /// [`Image::gif`] and [`Image::webp`] write all of it. Anything else opens as usual.
    pub fn open_moving(bytes: &[u8]) -> Result<Self> {
        Self::open_moving_within(bytes, &Limits::default())
    }

    /// The same, with limits of your own. They count for all of its pictures together.
    pub fn open_moving_within(bytes: &[u8], limits: &Limits) -> Result<Self> {
        calmly(|| {
            let (first, format) = decoder(bytes, limits)?;
            let (w, h) = first.dimensions();
            drop(first);
            let source = Cursor::new(bytes);
            let frames = match format {
                ImageFormat::Gif => GifDecoder::new(source).map_err(unreadable)?.into_frames(),
                ImageFormat::WebP => {
                    let webp = WebPDecoder::new(source).map_err(unreadable)?;
                    if !webp.has_animation() {
                        return Self::open_within(bytes, limits);
                    }
                    webp.into_frames()
                }
                _ => return Self::open_within(bytes, limits),
            };
            if w > LONGEST || h > LONGEST {
                return Err(too_large());
            }
            let most = limits.pixels / (u64::from(w) * u64::from(h));
            let mut all = Vec::new();
            for frame in frames {
                let frame = match frame {
                    Ok(frame) => frame,
                    // Cut off in the middle: what is there still moves.
                    Err(_) if !all.is_empty() => break,
                    Err(error) => return Err(unreadable(error)),
                };
                if all.len() as u64 >= most {
                    return Err(too_large());
                }
                let shown = Duration::from(frame.delay());
                all.push(Frame { pixels: frame.into_buffer().into(), shown });
            }
            if all.is_empty() {
                return Err(unreadable("it has no pictures"));
            }
            // All of one kind.
            let clear = |frame: &Frame| {
                frame.pixels.as_bytes().as_chunks::<4>().0.iter().any(|dot| dot[3] < 255)
            };
            if !all.iter().any(clear) {
                for frame in &mut all {
                    frame.pixels = std::mem::take(&mut frame.pixels).into_rgb8().into();
                }
            }
            Ok(Self::of(all, Pending::default()))
        })
    }
}
