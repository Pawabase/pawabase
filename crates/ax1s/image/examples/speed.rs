//! How long things take: `cargo run --release -p ax1s-image --example speed -- photo.jpg`

use ax1s_image::{Change, Focus, Format, Image, Images, Info, Result};
use image::{DynamicImage, ImageReader, imageops::FilterType};
use std::{
    hint::black_box,
    io::Cursor,
    time::{Duration, Instant},
};

/// The middle one of some, so that a busy moment does not count.
fn time<T>(name: &str, times: usize, mut work: impl FnMut() -> T) {
    let mut all: Vec<Duration> = (0..times)
        .map(|_| {
            let start = Instant::now();
            black_box(work());
            start.elapsed()
        })
        .collect();
    all.sort();
    println!("{name:<44}{:>10.2?}", all[times / 2]);
}

/// Something with edges and soft parts, 12 megapixels.
fn made_up() -> Result<Vec<u8>> {
    let (w, h) = (4000u32, 3000u32);
    let mut pixels = Vec::with_capacity((w * h * 3) as usize);
    for y in 0..h {
        for x in 0..w {
            let wave = ((x as f32 / 90.0).sin() * (y as f32 / 70.0).cos() * 90.0) as i32;
            let grain = (x.wrapping_mul(y ^ 0x5bd1) >> 7 & 15) as i32;
            pixels.extend(
                [128 + wave + grain, 110 - wave / 2 + grain, 90 + wave / 3].map(|n| n as u8),
            );
        }
    }
    Image::from_pixels(w, h, pixels).expect("three for every pixel").jpeg(90)
}

/// How it is done with the `image` package alone.
fn plain(file: &[u8], filter: FilterType) -> DynamicImage {
    let reader = ImageReader::new(Cursor::new(file)).with_guessed_format().unwrap();
    reader.decode().unwrap().resize_to_fill(800, 600, filter)
}

fn main() -> Result<()> {
    let file = match std::env::args().nth(1) {
        Some(path) => std::fs::read(path)?,
        None => made_up()?,
    };
    let info = Info::read(&file)?;
    println!("{} × {}, {} KB\n", info.width, info.height, file.len() / 1024);

    let photo = Image::open(&file)?;
    let small = photo.clone().cover(800, 600, Focus::Middle);
    time("read its size", 99, || Info::read(&file));
    time("open", 9, || Image::open(&file));
    time("cover 800 × 600", 15, || photo.clone().cover(800, 600, Focus::Middle).pixels());
    time("cover 800 × 600, smart", 15, || photo.clone().cover(800, 600, Focus::Smart).pixels());
    time("the same with `image` (Lanczos3)", 5, || {
        DynamicImage::from(
            image::RgbImage::from_raw(info.width, info.height, photo.clone().pixels()).unwrap(),
        )
        .resize_to_fill(800, 600, FilterType::Lanczos3)
    });
    println!();
    for format in [Format::Webp, Format::Jpeg, Format::Png] {
        let size = small.clone().write(format, format.quality())?.len() / 1024;
        time(&format!("write {format}, {size} KB"), 9, || {
            small.clone().write(format, format.quality())
        });
    }
    #[cfg(feature = "avif")]
    time(&format!("write avif, {} KB", small.clone().avif(60)?.len() / 1024), 3, || {
        small.clone().avif(60)
    });
    println!();
    time("blurhash", 15, || photo.blurhash());
    time("fingerprint", 15, || photo.fingerprint());
    println!();
    let change: Change = "w=800&h=600&fit=cover&f=webp".parse()?;
    time("all of it, to webp", 9, || change.make(&file));
    let jpeg: Change = "w=800&h=600&fit=cover&f=jpeg".parse()?;
    time("all of it, to jpeg", 9, || jpeg.make(&file));
    time("all of it, to jpeg, with `image`", 5, || {
        let mut out = Vec::new();
        plain(&file, FilterType::Lanczos3)
            .write_to(&mut Cursor::new(&mut out), image::ImageFormat::Jpeg)
    });

    let runtime = tokio::runtime::Runtime::new()?;
    runtime.block_on(async {
        let images = Images::new();
        let start = Instant::now();
        let mut all = tokio::task::JoinSet::new();
        for i in 0..100 {
            let (images, change, file) = (images.clone(), change.clone(), file.clone());
            all.spawn(async move {
                images.get(&i.to_string(), &change, async || Ok(file)).await.unwrap()
            });
        }
        all.join_all().await;
        println!("{:<44}{:>10.2?}", "100 different photos at once", start.elapsed());
        let start = Instant::now();
        for _ in 0..100_000 {
            black_box(images.get("1", &change, async || Ok(Vec::new())).await?);
        }
        println!("{:<44}{:>10.2?}", "one that is kept", start.elapsed() / 100_000);
        Ok(())
    })
}
