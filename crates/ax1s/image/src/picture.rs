//! A picture that is open.

use crate::Color;
use ::image::{DynamicImage, ImageBuffer, Rgb, Rgba, metadata::Orientation};
use moxcms::{ColorProfile, Layout, TransformOptions};
use std::{fmt, sync::Arc, time::Duration};

/// The longest side that a result can have. WebP takes no more.
pub(crate) const LONGEST: u32 = 16_383;

/// A picture that is open. Every change gives the picture back, so they are written one after the
/// other, and nothing goes wrong before it is written.
///
/// ```
/// use ax1s_image::{Focus, Image};
///
/// # let bytes = Image::blank(900, 600, "#ff8800".parse()?).jpeg(90)?;
/// let photo = Image::open(&bytes)?;
/// let large = photo.clone().fit(1600, 1600).webp(80)?; // a clone copies no pixels
/// let small = photo.cover(200, 200, Focus::Smart).webp(75)?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Clone)]
#[must_use = "it changes nothing by itself: write it with `webp`, `jpeg`, …"]
pub struct Image {
    /// At least one.
    pub(crate) frames: Arc<Vec<Frame>>,
    pub(crate) pending: Pending,
}

/// One picture of a moving one, or the only one.
#[derive(Clone)]
pub(crate) struct Frame {
    /// Always `Rgb8` or `Rgba8`.
    pub pixels: DynamicImage,
    pub shown: Duration,
}

/// What still has to be done to every pixel. It waits until the picture is small, when that is
/// what comes first.
#[derive(Clone)]
pub(crate) struct Pending {
    pub turn: Orientation,
    pub colors: Option<Arc<ColorProfile>>,
}

impl Default for Pending {
    fn default() -> Self {
        Self { turn: Orientation::NoTransforms, colors: None }
    }
}

/// Whether width and height change places.
pub(crate) fn on_its_side(turn: Orientation) -> bool {
    use Orientation::{Rotate90, Rotate90FlipH, Rotate270, Rotate270FlipH};
    matches!(turn, Rotate90 | Rotate270 | Rotate90FlipH | Rotate270FlipH)
}

impl Image {
    pub(crate) fn of(frames: Vec<Frame>, pending: Pending) -> Self {
        Self { frames: Arc::new(frames), pending }
    }

    /// One color, for a background.
    pub fn blank(width: u32, height: u32, color: Color) -> Self {
        let (w, h) = (width.clamp(1, LONGEST), height.clamp(1, LONGEST));
        let Color(r, g, b, a) = color;
        let pixels = match a {
            255 => ImageBuffer::from_pixel(w, h, Rgb([r, g, b])).into(),
            _ => ImageBuffer::from_pixel(w, h, Rgba([r, g, b, a])).into(),
        };
        Self::still(pixels)
    }

    /// From pixels that you have: three bytes for each, or four with how much it covers. `None`
    /// when there are not as many as there should be.
    pub fn from_pixels(width: u32, height: u32, pixels: Vec<u8>) -> Option<Self> {
        let count = u64::from(width) * u64::from(height);
        if count == 0 || width > LONGEST || height > LONGEST {
            return None;
        }
        let pixels = if pixels.len() as u64 == count * 3 {
            ImageBuffer::<Rgb<u8>, _>::from_raw(width, height, pixels)?.into()
        } else if pixels.len() as u64 == count * 4 {
            ImageBuffer::<Rgba<u8>, _>::from_raw(width, height, pixels)?.into()
        } else {
            return None;
        };
        Some(Self::still(pixels))
    }

    pub(crate) fn still(pixels: DynamicImage) -> Self {
        Self::of(vec![Frame { pixels, shown: Duration::ZERO }], Pending::default())
    }

    /// The first, which every picture has.
    pub(crate) fn first(&self) -> &DynamicImage {
        &self.frames[0].pixels
    }

    /// How wide it is.
    pub fn width(&self) -> u32 {
        self.size().0
    }

    /// How high it is.
    pub fn height(&self) -> u32 {
        self.size().1
    }

    /// How wide and how high.
    pub fn size(&self) -> (u32, u32) {
        let (w, h) = (self.first().width(), self.first().height());
        if on_its_side(self.pending.turn) { (h, w) } else { (w, h) }
    }

    /// Whether something behind it can be seen.
    pub fn is_clear(&self) -> bool {
        self.frames.iter().any(|frame| frame.pixels.color().has_alpha())
    }

    /// How many pictures it is made of. More than one moves.
    pub fn frames(&self) -> usize {
        self.frames.len()
    }

    /// The pixels of the first picture: three bytes for each, or four when [`Image::is_clear`].
    pub fn pixels(self) -> Vec<u8> {
        let mut frames = Arc::unwrap_or_clone(self.settle().frames);
        frames.swap_remove(0).pixels.into_bytes()
    }

    /// Changes every picture in it.
    pub(crate) fn each(self, change: impl Fn(DynamicImage) -> DynamicImage) -> Self {
        let Self { frames, pending } = self;
        let frames = Arc::unwrap_or_clone(frames)
            .into_iter()
            .map(|Frame { pixels, shown }| Frame { pixels: change(pixels), shown })
            .collect();
        Self::of(frames, pending)
    }

    /// Does what was pending: from here on, the pixels are as they are seen.
    pub(crate) fn settle(self) -> Self {
        let Pending { turn, colors } = self.pending.clone();
        if turn == Orientation::NoTransforms && colors.is_none() {
            return self;
        }
        let mut image = self.each(|mut pixels| {
            if let Some(colors) = &colors {
                to_srgb(&mut pixels, colors);
            }
            pixels.apply_orientation(turn);
            pixels
        });
        image.pending = Pending::default();
        image
    }

    /// Changes every pixel: red, green, blue and how much it covers.
    pub(crate) fn dots(self, change: impl Fn([u8; 4]) -> [u8; 4]) -> Self {
        self.settle().each(|mut pixels| {
            match &mut pixels {
                DynamicImage::ImageRgb8(buffer) => {
                    for dot in buffer.pixels_mut() {
                        let [r, g, b, _] = change([dot.0[0], dot.0[1], dot.0[2], 255]);
                        dot.0 = [r, g, b];
                    }
                }
                DynamicImage::ImageRgba8(buffer) => {
                    for dot in buffer.pixels_mut() {
                        dot.0 = change(dot.0);
                    }
                }
                _ => {}
            }
            pixels
        })
    }
}

/// Cameras of phones see more colors than most screens show, and note that in the file. Without
/// this, their pictures look pale.
fn to_srgb(pixels: &mut DynamicImage, from: &ColorProfile) {
    let (layout, channels) = match pixels {
        DynamicImage::ImageRgba8(_) => (Layout::Rgba, 4),
        _ => (Layout::Rgb, 3),
    };
    let options = TransformOptions::default();
    let srgb = ColorProfile::new_srgb();
    let Ok(transform) = from.create_transform_8bit(layout, &srgb, layout, options) else {
        return;
    };
    let row = pixels.width() as usize * channels;
    let bytes: &mut [u8] = match pixels {
        DynamicImage::ImageRgba8(buffer) => buffer,
        DynamicImage::ImageRgb8(buffer) => buffer,
        _ => return,
    };
    let mut before = vec![0; row];
    for line in bytes.chunks_exact_mut(row) {
        before.copy_from_slice(line);
        if transform.transform(&before, line).is_err() {
            line.copy_from_slice(&before);
        }
    }
}

impl fmt::Debug for Image {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (w, h) = self.size();
        write!(f, "Image({w}×{h}, {} frames)", self.frames())
    }
}
