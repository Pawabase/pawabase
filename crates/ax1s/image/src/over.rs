//! One picture on another.

use crate::{Color, Focus, Image};
use ::image::{DynamicImage, GenericImageView, Rgb, Rgba};

/// Mixes a color onto another, by how much it covers.
fn mix(under: [u8; 4], over: [u8; 4]) -> [u8; 4] {
    match (over[3], under[3]) {
        (255, _) => over,
        (0, _) => under,
        (cover, base) => {
            let (cover, base) = (u32::from(cover), u32::from(base));
            let rest = base * (255 - cover) / 255;
            let all = cover + rest;
            let one = |i: usize| {
                let sum = u32::from(over[i]) * cover + u32::from(under[i]) * rest;
                ((sum + all / 2) / all) as u8
            };
            [one(0), one(1), one(2), all as u8]
        }
    }
}

/// Lays a picture on another, which stays as large as it is.
pub(crate) fn lay(mut under: DynamicImage, over: &DynamicImage, x: i64, y: i64) -> DynamicImage {
    let (w, h) = (i64::from(under.width()), i64::from(under.height()));
    let columns = (-x).max(0)..i64::from(over.width()).min(w - x);
    let rows = (-y).max(0)..i64::from(over.height()).min(h - y);
    for row in rows {
        for column in columns.clone() {
            // Both are inside by now.
            let dot = over.get_pixel(column as u32, row as u32).0;
            let (x, y) = ((column + x) as u32, (row + y) as u32);
            match &mut under {
                DynamicImage::ImageRgb8(buffer) => {
                    let Rgb([r, g, b]) = *buffer.get_pixel(x, y);
                    let [r, g, b, _] = mix([r, g, b, 255], dot);
                    buffer.put_pixel(x, y, Rgb([r, g, b]));
                }
                DynamicImage::ImageRgba8(buffer) => {
                    let below = buffer.get_pixel(x, y).0;
                    buffer.put_pixel(x, y, Rgba(mix(below, dot)));
                }
                _ => {}
            }
        }
    }
    under
}

impl Image {
    /// Lays another picture on it, such as a logo, this many pixels from the edge.
    ///
    /// ```
    /// # use ax1s_image::{Color, Focus, Image};
    /// # let (photo, logo) = (Image::blank(900, 600, Color::WHITE), Image::blank(90, 40, Color::BLACK));
    /// let marked = photo.over(&logo.fade(0.6), Focus::BottomRight, 24);
    /// ```
    pub fn over(self, other: &Image, place: Focus, margin: u32) -> Self {
        let other = other.clone().settle();
        let ((w, h), (ow, oh)) = (self.size(), other.size());
        let (fx, fy) = place.point();
        let at = |all: u32, own: u32, focus: f64| {
            let room = i64::from(all) - i64::from(own);
            let edge = i64::from(margin);
            // In the middle, the edges do not matter.
            let spot = (room as f64 * focus).round() as i64;
            if room > 2 * edge { spot.clamp(edge, room - edge) } else { spot }
        };
        let (x, y) = (at(w, ow, fx), at(h, oh, fy));
        self.settle().each(|pixels| lay(pixels, other.first(), x, y))
    }

    /// Puts a color behind it, so that nothing can be seen through it.
    pub fn on(self, color: Color) -> Self {
        if !self.is_clear() {
            return self;
        }
        let Color(r, g, b, _) = color;
        self.settle().each(|pixels| match pixels {
            DynamicImage::ImageRgba8(buffer) => {
                let mut flat = Vec::with_capacity(buffer.len() / 4 * 3);
                for dot in buffer.pixels() {
                    flat.extend_from_slice(&mix([r, g, b, 255], dot.0)[..3]);
                }
                let (w, h) = buffer.dimensions();
                ::image::RgbImage::from_raw(w, h, flat).expect("three for every pixel").into()
            }
            pixels => pixels,
        })
    }

    /// The first picture on white, as red, green and blue.
    pub(crate) fn pixels_rgb(&self) -> Vec<u8> {
        self.clone().on(Color::WHITE).pixels()
    }
}
