//! Turning, and how it looks.

use crate::Image;
use ::image::{DynamicImage, GenericImageView, metadata::Orientation};

/// A number between 0 and 255.
fn byte(n: f32) -> u8 {
    // Out of range ends at the edge, and what is no number at 0.
    (n + 0.5) as u8
}

fn light([r, g, b, _]: [u8; 4]) -> f32 {
    f32::from(r) * 0.2126 + f32::from(g) * 0.7152 + f32::from(b) * 0.0722
}

/// What every pixel becomes, looked up instead of counted.
fn table(change: impl Fn(f32) -> f32) -> [u8; 256] {
    std::array::from_fn(|n| byte(change(n as f32)))
}

impl Image {
    fn turned(self, turn: Orientation) -> Self {
        let mut image = self.settle();
        image.pending.turn = turn;
        image
    }

    /// Turns it to the right by 90, 180 or 270 degrees, or to the left by -90.
    ///
    /// # Panics
    /// When it is something in between.
    #[track_caller]
    pub fn rotate(self, degrees: i32) -> Self {
        match degrees.rem_euclid(360) {
            0 => self,
            90 => self.turned(Orientation::Rotate90),
            180 => self.turned(Orientation::Rotate180),
            270 => self.turned(Orientation::Rotate270),
            _ => panic!("Image::rotate takes 90, 180 or 270, and not {degrees}."),
        }
    }

    /// Left becomes right, as in a mirror.
    pub fn mirror(self) -> Self {
        self.turned(Orientation::FlipHorizontal)
    }

    /// Above becomes below.
    pub fn flip(self) -> Self {
        self.turned(Orientation::FlipVertical)
    }

    /// Blurs it: about this many pixels far, up to 200.
    pub fn blur(self, pixels: f32) -> Self {
        if pixels.is_nan() || pixels <= 0.0 {
            return self;
        }
        let far = pixels.min(200.0);
        self.settle().each(|pixels| pixels.fast_blur(far))
    }

    /// Makes edges clearer. 1 is good after making a picture much smaller, 3 is a lot.
    pub fn sharpen(self, amount: f32) -> Self {
        if amount.is_nan() || amount <= 0.0 {
            return self;
        }
        let amount = amount.min(10.0) * 0.5;
        self.settle().each(|mut pixels| {
            let soft = pixels.fast_blur(1.0);
            let channels = usize::from(pixels.color().channel_count());
            let bytes: &mut [u8] = match &mut pixels {
                DynamicImage::ImageRgb8(buffer) => buffer,
                DynamicImage::ImageRgba8(buffer) => buffer,
                _ => return pixels,
            };
            for (dot, soft) in
                bytes.chunks_exact_mut(channels).zip(soft.as_bytes().chunks_exact(channels))
            {
                for (own, soft) in dot.iter_mut().zip(soft).take(3) {
                    let (n, soft) = (f32::from(*own), f32::from(*soft));
                    *own = byte(n + (n - soft) * amount);
                }
            }
            pixels
        })
    }

    /// Without colors.
    pub fn gray(self) -> Self {
        self.saturation(0.0)
    }

    /// How strong the colors are: 0 is gray, 1 is as it is, 1.5 is strong.
    pub fn saturation(self, by: f32) -> Self {
        self.dots(|dot| {
            let gray = light(dot);
            let one = |n: u8| byte(gray + (f32::from(n) - gray) * by);
            [one(dot[0]), one(dot[1]), one(dot[2]), dot[3]]
        })
    }

    /// How bright it is: 1 is as it is, 1.2 is brighter, 0.5 is half.
    pub fn brightness(self, by: f32) -> Self {
        self.looked_up(table(|n| n * by))
    }

    /// How far light and dark are apart: 1 is as it is, 1.2 is more.
    pub fn contrast(self, by: f32) -> Self {
        self.looked_up(table(|n| (n - 128.0) * by + 128.0))
    }

    fn looked_up(self, table: [u8; 256]) -> Self {
        self.dots(|[r, g, b, a]| {
            [table[usize::from(r)], table[usize::from(g)], table[usize::from(b)], a]
        })
    }

    /// Lets what is behind it shine through: 1 is as it is, 0 is gone.
    pub fn fade(self, by: f32) -> Self {
        let table = table(|n| n * by.clamp(0.0, 1.0));
        self.clearable().dots(|[r, g, b, a]| [r, g, b, table[usize::from(a)]])
    }

    fn clearable(self) -> Self {
        self.each(|pixels| pixels.into_rgba8().into())
    }

    /// Rounds the corners, by this many pixels.
    pub fn round(self, radius: u32) -> Self {
        let mut image = self.settle();
        let (w, h) = image.size();
        let radius = radius.min(w / 2).min(h / 2);
        if radius == 0 {
            return image;
        }
        image = image.clearable();
        // The middle of the round corner that is nearest, and how far the pixel is from it.
        let far = |n: u32, all: u32| {
            let (n, all, r) = (n as f32 + 0.5, all as f32, radius as f32);
            (r - n).max(n - (all - r)).max(0.0)
        };
        image.each(|mut pixels| {
            if let DynamicImage::ImageRgba8(buffer) = &mut pixels {
                for (x, y, dot) in buffer.enumerate_pixels_mut() {
                    let out = far(x, w).hypot(far(y, h)) - radius as f32;
                    let inside = (0.5 - out).clamp(0.0, 1.0);
                    if inside < 1.0 {
                        dot.0[3] = byte(f32::from(dot.0[3]) * inside);
                    }
                }
            }
            pixels
        })
    }

    /// A circle, cut from the middle.
    pub fn circle(self) -> Self {
        let side = self.width().min(self.height());
        let (x, y) = ((self.width() - side) / 2, (self.height() - side) / 2);
        self.crop(x, y, side, side).round(side / 2)
    }

    /// Cuts off edges of one color, such as the white around a logo. `off` is how different a
    /// pixel can be and still belong to the edge: 10 is good for a scan, 0 is exact.
    pub fn trim(self, off: u8) -> Self {
        let image = self.settle();
        let pixels = image.first();
        let (w, h) = image.size();
        let edge = pixels.get_pixel(0, 0).0;
        let same = |x: u32, y: u32| {
            let dot = pixels.get_pixel(x, y).0;
            // What cannot be seen has no color.
            (dot[3] == 0 && edge[3] == 0) || dot.iter().zip(edge).all(|(a, b)| a.abs_diff(b) <= off)
        };
        let row = |y: &u32| (0..w).any(|x| !same(x, *y));
        let (Some(top), Some(bottom)) = ((0..h).find(row), (0..h).rev().find(row)) else {
            return image; // It is all of one color.
        };
        let column = |x: &u32| (top..=bottom).any(|y| !same(*x, y));
        let left = (0..w).find(column).unwrap_or(0);
        let right = (0..w).rev().find(column).unwrap_or(w - 1);
        image.crop(left, top, right - left + 1, bottom - top + 1)
    }
}
