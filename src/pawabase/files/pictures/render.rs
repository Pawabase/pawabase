//! Opens a picture, changes it and writes it again. Slow and hungry, so it runs on a thread for
//! blocking work.

use std::io::Cursor;

use crate::engine::{Error, Result};
use axum::http::StatusCode;
use image::{
    DynamicImage, ExtendedColorType, ImageDecoder, ImageEncoder, ImageReader,
    codecs::{avif::AvifEncoder, jpeg::JpegEncoder, png::PngEncoder},
    imageops::FilterType,
};

use crate::files::pictures::{
    MOST_AVIF, MOST_MEMORY, MOST_PIXELS,
    transform::{Fit, Format, Transform},
};

/// The answer for a file that says it is a picture and cannot be opened.
pub(crate) fn unreadable() -> Error {
    Error::new(
        StatusCode::UNPROCESSABLE_ENTITY,
        "unreadable_picture",
        "The picture could not be read.",
    )
}

/// The answer for a picture above the limits.
pub(crate) fn too_big() -> Error {
    Error::new(
        StatusCode::UNPROCESSABLE_ENTITY,
        "picture_too_large",
        "The picture is too large to be changed: 25 MB and 40 million \
         pixels are the most.",
    )
}

/// Opens a picture, turns and resizes it, and writes it in the new format.
///
/// Its size is read before its pixels, so a tiny file that claims to be a huge picture is
/// refused without opening it.
pub(crate) fn render(bytes: Vec<u8>, wish: &Transform, format: Format) -> Result<Vec<u8>> {
    let mut reader =
        ImageReader::new(Cursor::new(bytes)).with_guessed_format().map_err(|_| unreadable())?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(MOST_MEMORY);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().map_err(|_| unreadable())?;
    let (w, h) = decoder.dimensions();
    if w as u64 * h as u64 > MOST_PIXELS || decoder.total_bytes() > MOST_MEMORY {
        return Err(too_big());
    }
    let turned = decoder.orientation().map_err(|_| unreadable())?;
    let mut picture = DynamicImage::from_decoder(decoder).map_err(|_| unreadable())?;
    picture.apply_orientation(turned);
    let picture = match wish.rotate {
        90 => picture.rotate90(),
        180 => picture.rotate180(),
        270 => picture.rotate270(),
        _ => picture,
    };
    let picture = resize(picture, wish);
    encode(&picture, format, wish.quality)
}

/// Cuts the picture when it is to cover its box, then makes it smaller or larger.
fn resize(picture: DynamicImage, wish: &Transform) -> DynamicImage {
    let (w, h) = (picture.width(), picture.height());
    let (to_w, to_h) = wish.size(w, h);
    let picture = if wish.fit == Fit::Cover && wish.width.is_some() && wish.height.is_some() {
        // the middle of it, in the shape asked for
        let by = (w as f64 / to_w as f64).min(h as f64 / to_h as f64);
        let (cut_w, cut_h) = (
            ((to_w as f64 * by).round() as u32).clamp(1, w),
            ((to_h as f64 * by).round() as u32).clamp(1, h),
        );
        picture.crop_imm((w - cut_w) / 2, (h - cut_h) / 2, cut_w, cut_h)
    } else {
        picture
    };
    let (w, h) = (picture.width(), picture.height());
    if (w, h) == (to_w, to_h) {
        return picture;
    }
    // most of the way with something quick, the rest with something good
    let picture = if w / to_w > 3 && h / to_h > 3 {
        picture.thumbnail_exact(to_w * 2, to_h * 2)
    } else {
        picture
    };
    picture.resize_exact(to_w, to_h, FilterType::Lanczos3)
}

/// Writes the picture as a file of this format.
fn encode(picture: &DynamicImage, format: Format, quality: u8) -> Result<Vec<u8>> {
    let (w, h) = (picture.width(), picture.height());
    let mut out = Vec::new();
    match format {
        Format::Webp => {
            return Ok(if picture.color().has_alpha() {
                webp::Encoder::from_rgba(&picture.to_rgba8(), w, h).encode(quality as f32)
            } else {
                webp::Encoder::from_rgb(&picture.to_rgb8(), w, h).encode(quality as f32)
            }
            .to_vec());
        }
        Format::Avif if w as u64 * h as u64 > MOST_AVIF => {
            return Err(Error::invalid(
                "A picture this large is not written as AVIF. Ask for a smaller \
                 one, or for webp.",
            ));
        }
        Format::Avif => AvifEncoder::new_with_speed_quality(&mut out, 9, quality)
            .with_num_threads(Some(1))
            .write_image(&picture.to_rgba8(), w, h, ExtendedColorType::Rgba8),
        Format::Png => PngEncoder::new(&mut out).write_image(
            &picture.to_rgba8(),
            w,
            h,
            ExtendedColorType::Rgba8,
        ),
        Format::Jpeg | Format::Auto => {
            // JPEG has nothing to see through: what was clear becomes white
            let mut flat = picture.to_rgba8();
            for p in flat.pixels_mut() {
                let a = p.0[3] as u32;
                for c in &mut p.0[..3] {
                    *c = ((*c as u32 * a + 255 * (255 - a)) / 255) as u8;
                }
            }
            JpegEncoder::new_with_quality(&mut out, quality).write_image(
                &DynamicImage::ImageRgba8(flat).to_rgb8(),
                w,
                h,
                ExtendedColorType::Rgb8,
            )
        }
    }
    .map_err(Error::internal)?;
    Ok(out)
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
