//! Guessing which part of a picture matters.

use crate::{
    Image,
    fit::{Part, inside, resize},
};

/// The longest side of the small picture that is looked at.
const SIDE: u32 = 96;

/// The best part in the shape of `to`.
pub(crate) fn part(image: &Image, to: (u32, u32)) -> Part {
    let size = image.size();
    // The small one is turned and colored, and the large one still waits.
    let small = inside((image.first().width(), image.first().height()), (SIDE, SIDE));
    let mut look = Image::still(resize(image.first(), None, small));
    look.pending = image.pending.clone();
    let look = look.settle();
    let (w, h) = look.size();
    let weights = weights(&look.pixels_rgb(), w as usize, h as usize);

    let (fw, fh) = (f64::from(size.0), f64::from(size.1));
    let by = (fw / f64::from(to.0)).min(fh / f64::from(to.1));
    let (pw, ph) = ((f64::from(to.0) * by).min(fw), (f64::from(to.1) * by).min(fh));
    // Only one side is cut, so the part moves along one line.
    let along = pw / fw < ph / fh;
    let (count, share) = if along { (w, pw / fw) } else { (h, ph / fh) };
    let mut line = vec![0.0; count as usize];
    for (i, weight) in weights.iter().enumerate() {
        line[if along { i % w as usize } else { i / w as usize }] += weight;
    }
    let length = ((f64::from(count) * share).round() as usize).clamp(1, line.len());
    let start = best(&line, length) as f64 / (line.len() - length).max(1) as f64;
    match along {
        true => Part { x: (fw - pw) * start, y: 0.0, w: pw, h: ph },
        false => Part { x: 0.0, y: (fh - ph) * start, w: pw, h: ph },
    }
}

/// Where the heaviest stretch begins. What is near its middle counts more than what is at its
/// edges, and of two that are the same, the one nearer the middle of the picture is taken.
fn best(line: &[f64], length: usize) -> usize {
    let last = line.len() - length;
    let total: f64 = line.iter().sum::<f64>().max(1e-9);
    let score = |start: usize| {
        let near = |i: usize| {
            let from_middle = (i as f64 + 0.5) / length as f64 * 2.0 - 1.0;
            1.0 - 0.35 * from_middle * from_middle
        };
        let stretch = &line[start..start + length];
        let own: f64 = stretch.iter().enumerate().map(|(i, weight)| weight * near(i)).sum();
        let off = (start as f64 - last as f64 / 2.0).abs() / line.len() as f64;
        own / total - 0.02 * off
    };
    (0..=last).max_by(|a, b| score(*a).total_cmp(&score(*b))).unwrap_or(0)
}

/// How much each pixel matters: skin, then edges, then strong colors.
fn weights(pixels: &[u8], w: usize, h: usize) -> Vec<f64> {
    let dot = |x: usize, y: usize| {
        let i = (y * w + x) * 3;
        [f64::from(pixels[i]), f64::from(pixels[i + 1]), f64::from(pixels[i + 2])]
    };
    let light = |x, y| {
        let [r, g, b] = dot(x, y);
        (r * 0.299 + g * 0.587 + b * 0.114) / 255.0
    };
    let mut all = Vec::with_capacity(w * h);
    for y in 0..h {
        for x in 0..w {
            let here = light(x, y);
            let around = [
                light(x.saturating_sub(1), y),
                light((x + 1).min(w - 1), y),
                light(x, y.saturating_sub(1)),
                light(x, (y + 1).min(h - 1)),
            ];
            let edge = around.iter().map(|near| (near - here).abs()).sum::<f64>();
            let [r, g, b] = dot(x, y);
            let (most, least) = (r.max(g).max(b), r.min(g).min(b));
            let strong = if most > 0.0 { (most - least) / most } else { 0.0 };
            all.push(edge + skin(r, g, b) * 1.6 + if here > 0.1 { strong * 0.2 } else { 0.0 });
        }
    }
    all
}

/// Whether this can be skin, of any person: what they share is the kind of color, and not how
/// light it is.
fn skin(r: f64, g: f64, b: f64) -> f64 {
    let sum = r + g + b;
    if sum < 90.0 || r <= g || g <= b * 0.9 {
        return 0.0;
    }
    let (r, g) = (r / sum, g / sum);
    let (off_r, off_g) = ((r - 0.44) / 0.07, (g - 0.32) / 0.035);
    (1.0 - off_r * off_r - off_g * off_g).max(0.0)
}
