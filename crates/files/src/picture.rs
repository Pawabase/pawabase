//! Pictures in another size, shape or format, made when first asked for and kept for the next time.
//!
//! A small file can hold a huge picture, so what is opened, what is made and how many at once are all bounded.

use std::{collections::HashMap, io::Cursor, path::PathBuf, sync::Arc, time::{Duration, SystemTime}};
use axum::{body::Body, http::{HeaderMap, HeaderValue, StatusCode, header}, response::Response};
use futures::StreamExt;
use image::{DynamicImage, ExtendedColorType, ImageDecoder, ImageEncoder, ImageFormat, ImageReader, codecs::{avif::AvifEncoder, jpeg::JpegEncoder, png::PngEncoder}, imageops::FilterType};
use kernel::{Error, Result, crypto::sha256};
use tokio::fs;
use crate::{Files, bucket::Bucket, object::Object, serve::{How, disposition, headers, unchanged}};

const MOST_BYTES: i64 = 25 << 20;
const MOST_PIXELS: u64 = 40_000_000;
const MOST_MEMORY: u64 = 200 << 20;
const LONGEST_SIDE: u32 = 4096;
/// AVIF takes so long to write that only pictures up to this size are.
const MOST_AVIF: u64 = 4_000_000;
/// All kept results together, in bytes.
const MOST_KEPT: u64 = 512 << 20;

#[derive(Clone, Copy, Debug, PartialEq)] enum Fit { Contain, Cover, Fill }
#[derive(Clone, Copy, Debug, PartialEq)] enum Format { Webp, Avif, Jpeg, Png, Auto }
#[derive(Clone, Debug, PartialEq)] pub struct Wish { width: Option<u32>, height: Option<u32>, fit: Fit, format: Option<Format>, quality: u8, /// Whether it was asked for, or is the bucket's own.
    chosen: bool, rotate: u32 }

impl Wish {
    /// Nothing when the address asks for the file as it is.
    pub fn read(query: &HashMap<String, String>) -> Result<Option<Self>> {
        let get = |long: &str, short: &str| query.get(long).or_else(|| query.get(short)).map(|v| v.trim().to_ascii_lowercase()).filter(|v| !v.is_empty());
        let number = |long: &str, short: &str, least: u32, most: u32| -> Result<Option<u32>> {
            let Some(text) = get(long, short) else { return Ok(None) };
            text.parse::<f64>().ok().filter(|n| *n >= least as f64 && *n <= most as f64).map(|n| Some(n.round() as u32)).ok_or_else(|| Error::invalid(format!("\"{long}\" goes from {least} to {most}.")))
        };
        let (width, height, quality) = (number("width", "w", 1, LONGEST_SIDE)?, number("height", "h", 1, LONGEST_SIDE)?, number("quality", "q", 1, 100)?);
        let rotate = match get("rotate", "rotate") { None => None, Some(r) => Some(r.parse::<i32>().ok().filter(|r| r % 90 == 0).map(|r| r.rem_euclid(360) as u32).ok_or_else(|| Error::invalid("\"rotate\" is 90, 180 or 270."))?) };
        let fit = match get("fit", "fit").as_deref() { None => None, Some("contain") => Some(Fit::Contain), Some("cover") => Some(Fit::Cover), Some("fill") => Some(Fit::Fill), _ => return Err(Error::invalid("\"fit\" is contain, cover or fill.")) };
        let format = match get("format", "f").as_deref() { None => None, Some("webp") => Some(Format::Webp), Some("avif") => Some(Format::Avif), Some("jpeg" | "jpg") => Some(Format::Jpeg), Some("png") => Some(Format::Png), Some("auto") => Some(Format::Auto), _ => return Err(Error::invalid("\"format\" is webp, avif, jpeg, png or auto.")) };
        if (width, height, quality, rotate, fit, format) == (None, None, None, None, None, None) { return Ok(None); }
        Ok(Some(Self { width, height, fit: fit.unwrap_or(Fit::Contain), format, quality: quality.unwrap_or(80) as u8, chosen: quality.is_some(), rotate: rotate.unwrap_or(0) }))
    }
    /// The size of the result of a picture this large.
    fn size(&self, w: u32, h: u32) -> (u32, u32) {
        let (fw, fh) = (w as f64, h as f64);
        let round = |n: f64| (n.round() as u32).clamp(1, LONGEST_SIDE);
        // a picture larger than any result can be is made smaller even when no size was asked for
        let most = LONGEST_SIDE as f64;
        match (self.width, self.height, self.fit) {
            (Some(w), Some(h), Fit::Cover | Fit::Fill) => (w, h),
            (w, h, _) => { let by = (w.map_or(most, f64::from) / fw).min(h.map_or(most, f64::from) / fh).min(1.0); (round(fw * by), round(fh * by)) }
        }
    }
}
fn unreadable() -> Error { Error::new(StatusCode::UNPROCESSABLE_ENTITY, "unreadable_picture", "The picture could not be read.") }
fn too_big() -> Error { Error::new(StatusCode::UNPROCESSABLE_ENTITY, "picture_too_large", "The picture is too large to be changed: 25 MB and 40 million pixels are the most.") }

fn make(bytes: Vec<u8>, wish: &Wish, format: Format) -> Result<Vec<u8>> {
    let mut reader = ImageReader::new(Cursor::new(bytes)).with_guessed_format().map_err(|_| unreadable())?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(MOST_MEMORY);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().map_err(|_| unreadable())?;
    let (w, h) = decoder.dimensions();
    if w as u64 * h as u64 > MOST_PIXELS || decoder.total_bytes() > MOST_MEMORY { return Err(too_big()); }
    let turned = decoder.orientation().map_err(|_| unreadable())?;
    let mut picture = DynamicImage::from_decoder(decoder).map_err(|_| unreadable())?;
    picture.apply_orientation(turned);
    let picture = match wish.rotate { 90 => picture.rotate90(), 180 => picture.rotate180(), 270 => picture.rotate270(), _ => picture };
    let picture = resize(picture, wish);
    write(&picture, format, wish.quality)
}
fn resize(picture: DynamicImage, wish: &Wish) -> DynamicImage {
    let (w, h) = (picture.width(), picture.height());
    let (to_w, to_h) = wish.size(w, h);
    let picture = if wish.fit == Fit::Cover && wish.width.is_some() && wish.height.is_some() {
        // the middle of it, in the shape asked for
        let by = (w as f64 / to_w as f64).min(h as f64 / to_h as f64);
        let (cut_w, cut_h) = (((to_w as f64 * by).round() as u32).clamp(1, w), ((to_h as f64 * by).round() as u32).clamp(1, h));
        picture.crop_imm((w - cut_w) / 2, (h - cut_h) / 2, cut_w, cut_h)
    } else { picture };
    let (w, h) = (picture.width(), picture.height());
    if (w, h) == (to_w, to_h) { return picture; }
    // most of the way with something quick, the rest with something good
    let picture = if w / to_w > 3 && h / to_h > 3 { picture.thumbnail_exact(to_w * 2, to_h * 2) } else { picture };
    picture.resize_exact(to_w, to_h, FilterType::Lanczos3)
}
fn write(picture: &DynamicImage, format: Format, quality: u8) -> Result<Vec<u8>> {
    let (w, h) = (picture.width(), picture.height());
    let mut out = Vec::new();
    match format {
        Format::Webp => return Ok(if picture.color().has_alpha() { webp::Encoder::from_rgba(&picture.to_rgba8(), w, h).encode(quality as f32) } else { webp::Encoder::from_rgb(&picture.to_rgb8(), w, h).encode(quality as f32) }.to_vec()),
        Format::Avif if w as u64 * h as u64 > MOST_AVIF => return Err(Error::invalid("A picture this large is not written as AVIF. Ask for a smaller one, or for webp.")),
        Format::Avif => AvifEncoder::new_with_speed_quality(&mut out, 9, quality).with_num_threads(Some(1)).write_image(&picture.to_rgba8(), w, h, ExtendedColorType::Rgba8),
        Format::Png => PngEncoder::new(&mut out).write_image(&picture.to_rgba8(), w, h, ExtendedColorType::Rgba8),
        Format::Jpeg | Format::Auto => {
            // JPEG has nothing to see through: what was clear becomes white
            let mut flat = picture.to_rgba8();
            for p in flat.pixels_mut() { let a = p.0[3] as u32; for c in &mut p.0[..3] { *c = ((*c as u32 * a + 255 * (255 - a)) / 255) as u8; } }
            JpegEncoder::new_with_quality(&mut out, quality).write_image(&DynamicImage::ImageRgba8(flat).to_rgb8(), w, h, ExtendedColorType::Rgb8)
        }
    }.map_err(Error::internal)?;
    Ok(out)
}
fn type_of(format: Format) -> (&'static str, &'static str) { match format { Format::Webp => ("image/webp", "webp"), Format::Avif => ("image/avif", "avif"), Format::Png => ("image/png", "png"), Format::Jpeg | Format::Auto => ("image/jpeg", "jpg") } }

impl Files {
    pub async fn picture(&self, bucket: &Bucket, object: &Object, mut wish: Wish, how: How, asked: &HeaderMap) -> Result<Response> {
        let own = match object.content_type.as_str() {
            "image/jpeg" => ImageFormat::Jpeg, "image/png" => ImageFormat::Png, "image/webp" => ImageFormat::WebP, "image/gif" => ImageFormat::Gif, "image/bmp" => ImageFormat::Bmp,
            _ => return Err(Error::new(StatusCode::UNSUPPORTED_MEDIA_TYPE, "not_a_picture", "Only JPEG, PNG, WebP, GIF and BMP pictures can be changed.")),
        };
        let limits = &bucket.pictures;
        if !limits.enabled { return Err(Error::forbidden("Pictures of this bucket are sent as they are: changing them is turned off.").code("pictures_off")); }
        if wish.width.is_some_and(|w| w > limits.max_width) || wish.height.is_some_and(|h| h > limits.max_height) { return Err(Error::invalid(format!("Pictures of this bucket go up to {} by {}.", limits.max_width, limits.max_height))); }
        if wish.format == Some(Format::Auto) && !limits.auto_format { return Err(Error::invalid("This bucket does not choose the format by itself. Ask for one.")); }
        if !wish.chosen { wish.quality = limits.quality; }
        if object.size > MOST_BYTES.min(limits.max_source_bytes) { return Err(too_big()); }
        let keep = match own { ImageFormat::Jpeg => Format::Jpeg, ImageFormat::WebP => Format::Webp, _ => Format::Png };
        let auto = wish.format == Some(Format::Auto);
        let format = match wish.format { None => keep, Some(Format::Auto) => if asked.get(header::ACCEPT).and_then(|a| a.to_str().ok()).is_some_and(|a| a.contains("image/webp")) { Format::Webp } else { keep_plain(keep) }, Some(format) => format };
        let (content_type, ending) = type_of(format);
        let named = content_type.trim_start_matches("image/");
        if wish.format.is_some() && !auto && !limits.formats.iter().any(|f| f == named) { return Err(Error::invalid(format!("Pictures of this bucket are not made as {named}."))); }
        let mark = sha256(&format!("1 {format:?} {wish:?}"))[..16].to_owned();
        let etag = format!("{}-{mark}", object.etag);
        let name = object.name.rsplit_once('.').filter(|(_, end)| !end.contains('/')).map_or(object.name.as_str(), |(start, _)| start);
        let mut response = Response::new(Body::empty());
        headers(&mut response, content_type, &disposition(content_type, &format!("{name}.{ending}"), how.save.as_deref()), &etag, object.updated_at, how.cache);
        if auto { response.headers_mut().append(header::VARY, HeaderValue::from_static("accept")); }
        if unchanged(asked, &etag, object.updated_at) { *response.status_mut() = StatusCode::NOT_MODIFIED; return Ok(response); }
        let line = { let mut lines = self.lines.lock().unwrap_or_else(|e| e.into_inner()); let line = lines.entry(bucket.name.clone()).or_insert_with(|| (limits.max_concurrent, Arc::new(tokio::sync::Semaphore::new(limits.max_concurrent)))); if line.0 != limits.max_concurrent { *line = (limits.max_concurrent, Arc::new(tokio::sync::Semaphore::new(limits.max_concurrent))); } line.1.clone() };
        let work = async { let _turn = line.acquire().await.map_err(Error::internal)?; self.made(object, wish, format, &mark).await };
        let bytes = tokio::time::timeout(Duration::from_secs(limits.timeout_seconds + 5), work).await.map_err(|_| Error::unavailable("The picture took too long to make."))??;
        if bytes.len() as u64 > limits.max_output_bytes { return Err(Error::new(StatusCode::UNPROCESSABLE_ENTITY, "picture_too_large", "The picture came out larger than this bucket allows. Ask for a smaller one.")); }
        response.headers_mut().insert(header::CONTENT_LENGTH, HeaderValue::from(bytes.len()));
        if !how.head { *response.body_mut() = Body::from(bytes); }
        Ok(response)
    }
    async fn made(&self, object: &Object, wish: Wish, format: Format, mark: &str) -> Result<Vec<u8>> {
        let folder = self.kept(&object.blob);
        let place = folder.join(mark);
        if let Some(bytes) = kept(&place).await { return Ok(bytes); }
        let busy = || Error::unavailable("Too many pictures are being made. Try again in a moment.");
        let permit = tokio::time::timeout(Duration::from_secs(15), self.pictures.clone().acquire_owned()).await.map_err(|_| busy())?.map_err(|_| busy())?;
        // someone before us in the line may have wanted the same
        if let Some(bytes) = kept(&place).await { return Ok(bytes); }
        let mut source = Vec::with_capacity(object.size.clamp(0, MOST_BYTES) as usize);
        if object.size > 0 {
            let mut stream = self.store.get(&object.blob, 0, object.size as u64 - 1).await?.ok_or_else(|| Error::internal(format!("the bytes of {}/{} are not in the store", object.bucket, object.name)))?;
            while let Some(part) = stream.next().await { source.extend_from_slice(&part.map_err(Error::internal)?); }
        }
        // the work goes on when the one who asked leaves, and so does its place in the line
        let bytes = tokio::task::spawn_blocking(move || { let _permit = permit; make(source, &wish, format) }).await.map_err(|_| unreadable())??;
        let saved: std::io::Result<()> = async { fs::create_dir_all(&folder).await?; let new = folder.join(kernel::id()); fs::write(&new, &bytes).await?; fs::rename(&new, &place).await }.await;
        if let Err(error) = saved { tracing::warn!(%error, "a picture could not be kept"); }
        Ok(bytes)
    }
    fn kept(&self, blob: &str) -> PathBuf { self.cache.join(blob) }
    pub async fn forget_pictures(&self, blob: &str) { let _ = fs::remove_dir_all(self.kept(blob)).await; }
    /// Lets go of the results nobody asked for the longest.
    pub async fn trim_pictures(&self) -> std::io::Result<()> {
        let root = self.cache.clone();
        tokio::task::spawn_blocking(move || {
            let mut all: Vec<(SystemTime, u64, PathBuf)> = vec![];
            for folder in std::fs::read_dir(&root)?.flatten() {
                let _ = std::fs::remove_dir(folder.path()); // only goes when it is empty
                for file in std::fs::read_dir(folder.path()).into_iter().flatten().flatten() { if let Ok(m) = file.metadata() { all.push((m.modified().unwrap_or(SystemTime::UNIX_EPOCH), m.len(), file.path())); } }
            }
            let mut held: u64 = all.iter().map(|f| f.1).sum();
            if held <= MOST_KEPT { return Ok(()); }
            all.sort();
            for (_, size, file) in all { if held <= MOST_KEPT / 4 * 3 { break; } if std::fs::remove_file(file).is_ok() { held -= size; } }
            Ok(())
        }).await.map_err(std::io::Error::other)?
    }
}
fn keep_plain(own: Format) -> Format { if own == Format::Webp { Format::Png } else { own } }
async fn kept(place: &PathBuf) -> Option<Vec<u8>> {
    let bytes = fs::read(place).await.ok()?;
    // when it was last wanted, to the hour
    if let Ok(file) = std::fs::File::open(place) && file.metadata().and_then(|m| m.modified()).ok().and_then(|m| m.elapsed().ok()).is_some_and(|age| age > Duration::from_secs(3600)) { let _ = file.set_modified(SystemTime::now()); }
    Some(bytes)
}
/// How many at once: each may hold two hundred megabytes for a moment.
pub fn line() -> Arc<tokio::sync::Semaphore> { Arc::new(tokio::sync::Semaphore::new(std::thread::available_parallelism().map_or(1, |n| (n.get() / 2).clamp(1, 2)))) }

#[cfg(test)]
mod tests {
    use super::*;
    fn wish(query: &str) -> Result<Option<Wish>> { Wish::read(&query.split('&').filter_map(|p| p.split_once('=')).map(|(k, v)| (k.into(), v.into())).collect()) }
    #[test]
    fn sizes() {
        for (asked, of, made) in [("w=100", (200, 100), (100, 50)), ("width=400", (200, 100), (200, 100)), ("w=50&h=50", (200, 100), (50, 25)), ("w=50&h=50&fit=cover", (200, 100), (50, 50)), ("w=300&h=10&fit=fill", (200, 100), (300, 10)), ("q=5", (8000, 2), (4096, 1)), ("h=1&fit=cover", (5000, 1000), (5, 1))] {
            assert_eq!(wish(asked).unwrap().unwrap().size(of.0, of.1), made, "{asked}");
        }
        for bad in ["w=0", "w=5000", "h=-1", "w=x", "q=101", "rotate=45", "fit=round", "format=exe", "w=NaN"] { assert!(wish(bad).is_err(), "{bad}"); }
        assert!(wish("download=1").unwrap().is_none());
    }
}
