//! What a picture looks like, in a few letters.

use crate::{
    Color, Image,
    fit::{inside, resize},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use std::f32::consts::PI;

/// How a picture looks, in 64 bits. Two that look the same have nearly the same, also when one is
/// smaller, or was written again in another format.
///
/// ```
/// use ax1s_image::Image;
/// # let bytes = Image::blank(90, 60, "#ff8800".parse()?).jpeg(90)?;
/// let photo = Image::open(&bytes)?;
/// let again = Image::open(&photo.clone().fit(50, 50).jpeg(60)?)?;
/// assert!(photo.fingerprint().distance(again.fingerprint()) <= 10);
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Fingerprint(pub u64);

impl Fingerprint {
    /// How many of the 64 differ. Up to about 10, it most likely is the same picture.
    pub fn distance(self, other: Self) -> u32 {
        (self.0 ^ other.0).count_ones()
    }
}

/// 83 letters that are safe nearly everywhere.
const LETTERS: &[u8; 83] =
    b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~";

fn write83(number: u32, length: u32, text: &mut String) {
    for i in (0..length).rev() {
        text.push(LETTERS[(number / 83u32.pow(i) % 83) as usize] as char);
    }
}

fn to_linear(n: u8) -> f32 {
    let n = f32::from(n) / 255.0;
    if n <= 0.04045 { n / 12.92 } else { ((n + 0.055) / 1.055).powf(2.4) }
}

fn to_srgb(n: f32) -> u32 {
    let n = n.clamp(0.0, 1.0);
    let n = if n <= 0.003_130_8 { n * 12.92 } else { 1.055 * n.powf(1.0 / 2.4) - 0.055 };
    (n * 255.0 + 0.5) as u32
}

impl Image {
    /// A tiny one of exactly this size, or of this shape at most this large.
    fn tiny(&self, to: (u32, u32), exact: bool) -> (Vec<u8>, usize, usize) {
        let first = self.first();
        // First roughly, so that turning and colors are quick.
        let rough = inside((first.width(), first.height()), (128, 128));
        let mut small = Self::still(resize(first, None, rough));
        small.pending = self.pending.clone();
        let small = small.settle().on(Color::WHITE);
        let small = if exact { small.stretch(to.0, to.1) } else { small.fit(to.0, to.1) };
        let (w, h) = small.size();
        (small.pixels(), w as usize, h as usize)
    }

    /// A blurry version in about 30 letters, to show while the picture loads. Browsers draw it
    /// with a small script: see blurha.sh.
    pub fn blurhash(&self) -> String {
        let (w, h) = self.size();
        let (across, down) = if w >= h { (4, 3) } else { (3, 4) };
        let (pixels, w, h) = self.tiny((32, 32), false);
        let linear: Vec<f32> = pixels.iter().map(|n| to_linear(*n)).collect();
        let factor = |i: usize, j: usize| {
            let mut sum = [0.0f32; 3];
            for (at, dot) in linear.as_chunks::<3>().0.iter().enumerate() {
                let (x, y) = ((at % w) as f32, (at / w) as f32);
                let wave =
                    (PI * i as f32 * x / w as f32).cos() * (PI * j as f32 * y / h as f32).cos();
                for (sum, n) in sum.iter_mut().zip(dot) {
                    *sum += wave * n;
                }
            }
            let scale = if (i, j) == (0, 0) { 1.0 } else { 2.0 } / (w * h) as f32;
            sum.map(|n| n * scale)
        };
        let all: Vec<[f32; 3]> = (0..down)
            .flat_map(|j| (0..across).map(move |i| (i, j)))
            .map(|(i, j)| factor(i, j))
            .collect();
        let (first, rest) = (all[0], &all[1..]);

        let most = rest.iter().flatten().fold(0.0f32, |most, n| most.max(n.abs()));
        let scale = ((most * 166.0 - 0.5) as u32).min(82);
        let most = (scale + 1) as f32 / 166.0;
        let mut text = String::with_capacity(28);
        write83((across - 1 + (down - 1) * 9) as u32, 1, &mut text);
        write83(scale, 1, &mut text);
        let [r, g, b] = first.map(to_srgb);
        write83(r << 16 | g << 8 | b, 4, &mut text);
        for factor in rest {
            let [r, g, b] = factor.map(|n| {
                let n = n / most;
                ((n.abs().sqrt().copysign(n) * 9.0 + 9.5) as u32).min(18)
            });
            write83(r * 19 * 19 + g * 19 + b, 2, &mut text);
        }
        text
    }

    /// The same as a tiny picture in a `data:` address: a few hundred letters, and no script.
    /// Use it as the background of the `<img>`.
    pub fn placeholder(&self) -> String {
        let (pixels, w, h) = self.tiny((16, 16), false);
        let small = Self::from_pixels(w as u32, h as u32, pixels);
        let png = small.and_then(|small| small.png().ok()).unwrap_or_default();
        format!("data:image/png;base64,{}", STANDARD.encode(png))
    }

    /// The color that there is most of, for what stands around it.
    pub fn color(&self) -> Color {
        let (pixels, ..) = self.tiny((64, 64), false);
        // Colors that are nearly the same count together: 16 steps for each of the three.
        let mut groups = vec![[0u32; 4]; 4096];
        for dot in pixels.as_chunks::<3>().0 {
            let at = |n: u8| usize::from(n >> 4);
            let group = &mut groups[at(dot[0]) << 8 | at(dot[1]) << 4 | at(dot[2])];
            group[0] += 1;
            for (sum, n) in group[1..].iter_mut().zip(dot) {
                *sum += u32::from(*n);
            }
        }
        let [count, r, g, b] = groups.into_iter().max_by_key(|group| group[0]).unwrap_or([1; 4]);
        let one = |sum: u32| ((sum + count / 2) / count.max(1)) as u8;
        Color(one(r), one(g), one(b), 255)
    }

    /// How it looks, for finding the same picture again.
    pub fn fingerprint(&self) -> Fingerprint {
        let (pixels, w, _) = self.tiny((9, 8), true);
        let light: Vec<u32> = pixels
            .as_chunks::<3>()
            .0
            .iter()
            .map(|dot| u32::from(dot[0]) * 299 + u32::from(dot[1]) * 587 + u32::from(dot[2]) * 114)
            .collect();
        // Whether it gets lighter from each to the next, and by more than noise.
        let bits = light
            .chunks_exact(w)
            .flat_map(|row| row.windows(2))
            .map(|pair| u64::from(pair[1] > pair[0] + 2000));
        Fingerprint(bits.fold(0, |all, bit| all << 1 | bit))
    }
}
