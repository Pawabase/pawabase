//! Making a picture the size it has to be.

use crate::{
    Color, Image,
    picture::{LONGEST, on_its_side},
    smart,
};
use ::image::{DynamicImage, ImageBuffer, metadata::Orientation};
use ax1s_core::{Error, Result};
use fast_image_resize::{
    FilterType, PixelType, ResizeAlg, ResizeOptions, Resizer,
    images::{Image as Target, ImageRef},
};
use std::{cell::RefCell, str::FromStr};

/// Which part matters most, when not all of it fits.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub enum Focus {
    /// The middle.
    #[default]
    Middle,
    /// The upper edge.
    Top,
    /// The lower edge.
    Bottom,
    /// The left edge.
    Left,
    /// The right edge.
    Right,
    /// The corner at the upper left.
    TopLeft,
    /// The corner at the upper right.
    TopRight,
    /// The corner at the lower left.
    BottomLeft,
    /// The corner at the lower right.
    BottomRight,
    /// Where most is to be seen: skin, bright colors and sharp edges. It is a guess, and a good
    /// one for people in front of something quiet.
    Smart,
    /// A point: from 0, 0 at the upper left to 1, 1 at the lower right.
    At(f32, f32),
}

impl Focus {
    /// As a point.
    pub(crate) fn point(self) -> (f64, f64) {
        match self {
            Self::Middle | Self::Smart => (0.5, 0.5),
            Self::Top => (0.5, 0.0),
            Self::Bottom => (0.5, 1.0),
            Self::Left => (0.0, 0.5),
            Self::Right => (1.0, 0.5),
            Self::TopLeft => (0.0, 0.0),
            Self::TopRight => (1.0, 0.0),
            Self::BottomLeft => (0.0, 1.0),
            Self::BottomRight => (1.0, 1.0),
            Self::At(x, y) => {
                let side = |n: f32| if n.is_finite() { f64::from(n.clamp(0.0, 1.0)) } else { 0.5 };
                (side(x), side(y))
            }
        }
    }
}

/// `middle`, `top`, `bottom-right`, `smart`, or a point such as `0.3,0.7`.
impl FromStr for Focus {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self> {
        Ok(match text {
            "middle" | "center" => Self::Middle,
            "top" => Self::Top,
            "bottom" => Self::Bottom,
            "left" => Self::Left,
            "right" => Self::Right,
            "top-left" => Self::TopLeft,
            "top-right" => Self::TopRight,
            "bottom-left" => Self::BottomLeft,
            "bottom-right" => Self::BottomRight,
            "smart" => Self::Smart,
            _ => {
                let point = text.split_once(',').and_then(|(x, y)| {
                    let side = |n: &str| n.parse::<f32>().ok().filter(|n| (0.0..=1.0).contains(n));
                    Some(Self::At(side(x)?, side(y)?))
                });
                point.ok_or_else(|| {
                    Error::invalid("\"focus\" is middle, top, bottom-right, smart, or 0.3,0.7.")
                })?
            }
        })
    }
}

/// A part of a picture.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct Part {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Part {
    /// The largest part in this shape.
    fn shaped(from: (u32, u32), to: (u32, u32), focus: (f64, f64)) -> Self {
        let (fw, fh) = (f64::from(from.0), f64::from(from.1));
        let by = (fw / f64::from(to.0)).min(fh / f64::from(to.1));
        let (w, h) = ((f64::from(to.0) * by).min(fw), (f64::from(to.1) * by).min(fh));
        Self { x: (fw - w) * focus.0, y: (fh - h) * focus.1, w, h }
    }

    /// The same part of the picture before it was turned, which is this large.
    fn before(self, turn: Orientation, (w, h): (u32, u32)) -> Self {
        let Self { x, y, w: pw, h: ph } = self;
        let (rw, rh) = (f64::from(w), f64::from(h));
        let side = |x, y| Self { x, y, w: ph, h: pw };
        match turn {
            Orientation::NoTransforms => self,
            Orientation::Rotate180 => Self { x: rw - x - pw, y: rh - y - ph, ..self },
            Orientation::FlipHorizontal => Self { x: rw - x - pw, ..self },
            Orientation::FlipVertical => Self { y: rh - y - ph, ..self },
            Orientation::Rotate90 => side(y, rh - x - pw),
            Orientation::Rotate270 => side(rw - y - ph, x),
            Orientation::Rotate90FlipH => side(y, x),
            Orientation::Rotate270FlipH => side(rw - y - ph, rh - x - pw),
        }
    }
}

thread_local! {
    /// It keeps what it works with, so the next picture is faster.
    static RESIZER: RefCell<Resizer> = RefCell::new(Resizer::new());
}

/// A part, or all, in another size. Clear pixels do not color their neighbors.
pub(crate) fn resize(from: &DynamicImage, part: Option<Part>, to: (u32, u32)) -> DynamicImage {
    let kind = if from.color().has_alpha() { PixelType::U8x4 } else { PixelType::U8x3 };
    let source = ImageRef::new(from.width(), from.height(), from.as_bytes(), kind)
        .expect("a picture has as many pixels as it says");
    let mut target = Target::new(to.0, to.1, kind);
    let filter = ResizeAlg::Convolution(FilterType::Lanczos3);
    let mut options = ResizeOptions::new().resize_alg(filter);
    if let Some(Part { x, y, w, h }) = part {
        // Counting with fractions can end a hair outside.
        let (fw, fh) = (f64::from(from.width()), f64::from(from.height()));
        let (x, y) = (x.clamp(0.0, fw - 1.0), y.clamp(0.0, fh - 1.0));
        options = options.crop(x, y, w.clamp(1.0, fw - x), h.clamp(1.0, fh - y));
    }
    RESIZER
        .with_borrow_mut(|resizer| resizer.resize(&source, &mut target, &options))
        .expect("the part is inside, and both are of one kind");
    let bytes = target.into_vec();
    match kind {
        PixelType::U8x4 => ImageBuffer::from_raw(to.0, to.1, bytes).map(DynamicImage::ImageRgba8),
        _ => ImageBuffer::from_raw(to.0, to.1, bytes).map(DynamicImage::ImageRgb8),
    }
    .expect("the target has as many pixels as asked for")
}

/// The size of a picture that has to fit in a box, and is never made larger.
pub(crate) fn inside(from: (u32, u32), to: (u32, u32)) -> (u32, u32) {
    let (w, h) = (f64::from(from.0), f64::from(from.1));
    let by = (f64::from(to.0) / w).min(f64::from(to.1) / h).min(1.0);
    let side = |n: f64| ((n * by).round() as u32).max(1);
    (side(w), side(h))
}

impl Image {
    /// All of it, inside a box of this size. It keeps its shape, and is never made larger.
    pub fn fit(self, width: u32, height: u32) -> Self {
        let to = inside(self.size(), (width.max(1), height.max(1)));
        if to == self.size() { self } else { self.sized(None, to) }
    }

    /// This wide, and as high as its shape makes it. Never larger than it is.
    pub fn fit_width(self, width: u32) -> Self {
        self.fit(width, u32::MAX)
    }

    /// This high, and as wide as its shape makes it. Never larger than it is.
    pub fn fit_height(self, height: u32) -> Self {
        self.fit(u32::MAX, height)
    }

    /// Exactly this size, all of it covered. What does not fit is cut off, and `focus` says what
    /// should stay.
    pub fn cover(self, width: u32, height: u32, focus: Focus) -> Self {
        let to = (width.clamp(1, LONGEST), height.clamp(1, LONGEST));
        let part = match focus {
            Focus::Smart => smart::part(&self, to),
            focus => Part::shaped(self.size(), to, focus.point()),
        };
        self.sized(Some(part), to)
    }

    /// Exactly this size, pulled into shape.
    pub fn stretch(self, width: u32, height: u32) -> Self {
        self.sized(None, (width.clamp(1, LONGEST), height.clamp(1, LONGEST)))
    }

    /// Exactly this size, all of it to be seen, with a color around it.
    pub fn pad(self, width: u32, height: u32, color: Color) -> Self {
        let small = self.fit(width, height).settle();
        let behind = Image::blank(width, height, color);
        let (w, h) = small.size();
        let at = |all: u32, own: u32| i64::from((all - own.min(all)) / 2);
        let (x, y) = (at(behind.width(), w), at(behind.height(), h));
        small.each(|pixels| crate::over::lay(behind.first().clone(), &pixels, x, y))
    }

    /// Cuts out a part. What is outside the picture is left away.
    pub fn crop(self, x: u32, y: u32, width: u32, height: u32) -> Self {
        let (w, h) = self.size();
        let (x, y) = (x.min(w - 1), y.min(h - 1));
        let (width, height) = (width.clamp(1, w - x), height.clamp(1, h - y));
        self.settle().each(|pixels| pixels.crop_imm(x, y, width, height))
    }

    /// Part and size are as it is seen. The pixels may still be waiting to be turned: turning a
    /// small picture is quicker than turning a large one.
    fn sized(self, part: Option<Part>, to: (u32, u32)) -> Self {
        let turn = self.pending.turn;
        let raw = (self.first().width(), self.first().height());
        let part = part.map(|part| part.before(turn, raw));
        let to = if on_its_side(turn) { (to.1, to.0) } else { to };
        let whole = Part { x: 0.0, y: 0.0, w: f64::from(raw.0), h: f64::from(raw.1) };
        if to == raw && part.is_none_or(|part| part == whole) {
            return self;
        }
        // Of large clones, the pixels need not be copied first.
        let frames = self.frames.iter().map(|frame| crate::picture::Frame {
            pixels: resize(&frame.pixels, part, to),
            shown: frame.shown,
        });
        Self::of(frames.collect(), self.pending.clone())
    }
}
