//! What comes out, and what is refused.

use ax1s_image::*;
use jpeg_encoder::{ColorType, Encoder};

/// Four corners in four colors: red, green, blue, white.
fn corners(w: u32, h: u32) -> Vec<u8> {
    let mut pixels = Vec::new();
    for y in 0..h {
        for x in 0..w {
            pixels.extend(match (x < w / 2, y < h / 2) {
                (true, true) => [255, 0, 0],
                (false, true) => [0, 255, 0],
                (true, false) => [0, 0, 255],
                (false, false) => [255, 255, 255],
            });
        }
    }
    pixels
}

fn at(image: &Image, x: u32, y: u32) -> [u8; 3] {
    let (w, h) = image.size();
    let pixels = image.clone().on(Color::WHITE).pixels();
    assert_eq!(pixels.len() as u32, w * h * 3);
    let i = ((y * w + x) * 3) as usize;
    [pixels[i], pixels[i + 1], pixels[i + 2]]
}

/// The names of the colors in the corners, row by row.
fn seen(image: &Image) -> String {
    let (w, h) = image.size();
    let name = |[r, g, b]: [u8; 3]| match (r > 128, g > 128, b > 128) {
        (true, false, false) => 'r',
        (false, true, false) => 'g',
        (false, false, true) => 'b',
        (true, true, true) => 'w',
        _ => '?',
    };
    let (l, t, r, b) = (w / 8, h / 8, w - 1 - w / 8, h - 1 - h / 8);
    [(l, t), (r, t), (l, b), (r, b)].map(|(x, y)| name(at(image, x, y))).into_iter().collect()
}

/// A photo from a phone that was held in one of the eight ways.
fn photo(turn: u8, w: u16, h: u16) -> Vec<u8> {
    let mut out = Vec::new();
    let mut encoder = Encoder::new(&mut out, 95);
    let exif = [
        b"II*\0\x08\0\0\0\x01\0\x12\x01\x03\0\x01\0\0\0",
        &[turn, 0, 0, 0][..],
        &[0; 4],
        b"GPS 51.5N 0.1W",
    ]
    .concat();
    encoder.add_exif_metadata(&exif).unwrap();
    encoder.encode(&corners(w.into(), h.into()), w, h, ColorType::Rgb).unwrap();
    out
}

#[test]
fn photos_stand_upright() -> Result<()> {
    // As viewers show them, from the standard.
    let ways = ["rgbw", "grwb", "wbgr", "bwrg", "rbgw", "brwg", "wgbr", "gwrb"];
    for (turn, wanted) in (1..).zip(ways) {
        let bytes = photo(turn, 64, 32);
        let image = Image::open(&bytes)?;
        let size = if turn > 4 { (32, 64) } else { (64, 32) };
        assert_eq!((image.size(), Info::read(&bytes)?.width), (size, size.0), "{turn}");
        assert_eq!(seen(&image), wanted, "{turn}");
        // Turning late gives the same as turning first, also when a part is cut out.
        assert_eq!(seen(&image.clone().fit(16, 16)), wanted, "{turn}");
        let part = |image: Image| image.cover(24, 8, Focus::At(0.1, 0.8));
        let (late, early) = (part(image.clone()), part(image.crop(0, 0, 64, 64)));
        assert_eq!(late.size(), (24, 8));
        let off = late.pixels().iter().zip(early.pixels()).map(|(a, b)| a.abs_diff(b)).max();
        assert!(off <= Some(24), "{turn}: {off:?}");
    }
    let written = Image::open(&photo(6, 64, 32))?.jpeg(90)?;
    assert!(!written.windows(3).any(|part| part == b"GPS" || part == b"Exi"));
    Ok(())
}

#[test]
fn wide_colors_become_right() -> Result<()> {
    let profile = moxcms::ColorProfile::new_display_p3().encode().unwrap();
    let mut bytes = Vec::new();
    let mut encoder = Encoder::new(&mut bytes, 100);
    encoder.add_icc_profile(&profile).unwrap();
    encoder.encode(&[200, 100, 50].repeat(256), 16, 16, ColorType::Rgb).unwrap();
    // What P3 (200, 100, 50) is in sRGB.
    let [r, g, b] = at(&Image::open(&bytes)?, 8, 8);
    assert!(r.abs_diff(214) < 5 && g.abs_diff(97) < 5 && b.abs_diff(33) < 8, "{r} {g} {b}");
    Ok(())
}

#[test]
fn sizes() -> Result<()> {
    let image = Image::from_pixels(90, 60, corners(90, 60)).unwrap();
    let size = |image: Image| image.size();
    assert_eq!(size(image.clone().fit(30, 30)), (30, 20));
    assert_eq!(size(image.clone().fit(500, 500)), (90, 60), "never larger");
    assert_eq!(size(image.clone().fit_width(45)), (45, 30));
    assert_eq!(size(image.clone().fit_height(6)), (9, 6));
    assert_eq!(size(image.clone().fit(1, 1)), (1, 1));
    assert_eq!(size(image.clone().cover(100, 100, Focus::Middle)), (100, 100));
    assert_eq!(size(image.clone().stretch(0, u32::MAX)), (1, 16_383));
    assert_eq!(size(image.clone().crop(80, 50, 100, 100)), (10, 10));
    assert_eq!(size(image.clone().crop(900, 900, 0, 0)), (1, 1));
    assert_eq!(seen(&image.clone().cover(40, 40, Focus::Middle)), "rgbw");
    assert_eq!(seen(&image.clone().cover(30, 60, Focus::Left)), "rrbb");
    assert_eq!(seen(&image.clone().rotate(90).mirror().flip()), "gwrb");
    let padded = image.clone().pad(90, 90, Color::BLACK);
    assert_eq!((padded.size(), at(&padded, 45, 5)), ((90, 90), [0, 0, 0]));
    assert!(Image::from_pixels(2, 2, vec![0; 11]).is_none());
    assert!(Image::from_pixels(u32::MAX, u32::MAX, vec![]).is_none());
    Ok(())
}

#[test]
fn every_format_comes_back() -> Result<()> {
    let image = Image::from_pixels(64, 48, corners(64, 48)).unwrap();
    let clear = image.clone().round(20);
    assert!(clear.is_clear() && !image.is_clear());
    for format in [Format::Webp, Format::Jpeg, Format::Png, Format::Gif] {
        let bytes = image.clone().write(format, 90)?;
        assert_eq!(
            Info::read(&bytes)?,
            Info { format: Some(format), width: 64, height: 48, moving: false }
        );
        let back = Image::open(&bytes)?;
        assert_eq!(seen(&back), "rgbw", "{format}");
        assert!(back.fingerprint().distance(image.fingerprint()) <= 4);
        let back = Image::open(&clear.clone().write(format, 90)?)?;
        assert_eq!(back.is_clear(), format != Format::Jpeg, "{format}");
        assert_eq!(
            at(&back, 0, 0),
            if format == Format::Jpeg { at(&back, 0, 0) } else { [255; 3] }
        );
    }
    let exact = Image::open(&clear.clone().webp_exact()?)?;
    assert_eq!(exact.pixels(), clear.clone().pixels());
    #[cfg(feature = "avif")]
    {
        let avif = image.clone().avif(60)?;
        assert_eq!(&avif[4..12], b"ftypavif");
    }
    Ok(())
}

fn moving() -> Vec<u8> {
    let colors = [[255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 255, 255]];
    let mut bytes = Vec::new();
    let mut encoder = image::codecs::gif::GifEncoder::new(&mut bytes);
    for color in colors {
        let pixels = image::RgbaImage::from_pixel(40, 20, image::Rgba(color));
        let delay = image::Delay::from_numer_denom_ms(100, 1);
        encoder.encode_frame(image::Frame::from_parts(pixels, 0, 0, delay)).unwrap();
    }
    drop(encoder);
    bytes
}

#[test]
fn what_moves_goes_on_moving() -> Result<()> {
    let gif = moving();
    assert!(Info::read(&gif)?.moving);
    assert_eq!(Image::open(&gif)?.frames(), 1);
    let image = Image::open_moving(&gif)?.fit(20, 20);
    assert_eq!((image.frames(), image.size()), (3, (20, 10)));
    for bytes in [image.clone().gif()?, image.clone().webp(80)?] {
        assert!(Info::read(&bytes)?.moving);
        assert_eq!(Image::open_moving(&bytes)?.frames(), 3);
    }
    let few = Limits::default().pixels(40 * 20 * 2);
    assert_eq!(Image::open_moving_within(&gif, &few).unwrap_err().status(), 413);
    Ok(())
}

#[test]
fn looks() -> Result<()> {
    let image = Image::from_pixels(64, 48, corners(64, 48)).unwrap();
    assert_eq!(at(&image.clone().gray(), 2, 2), [54; 3]);
    assert_eq!(at(&image.clone().brightness(0.5), 2, 2), [128, 0, 0]);
    assert_eq!(at(&image.clone().contrast(1.0), 2, 2), [255, 0, 0]);
    assert_eq!(at(&image.clone().fade(0.5), 2, 2), [255, 127, 127]);
    let _ = image.clone().blur(3.0).sharpen(1.0).blur(f32::NAN).sharpen(f32::INFINITY).pixels();
    assert_eq!(at(&image.clone().circle(), 0, 0), [255; 3]);
    let logo = Image::blank(10, 10, Color::BLACK);
    let marked = image.clone().over(&logo, Focus::BottomRight, 4);
    assert_eq!((at(&marked, 55, 39), at(&marked, 61, 45)), ([0; 3], [255; 3]));
    let _ = image.clone().over(&Image::blank(500, 500, Color::BLACK), Focus::Middle, 9).pixels();

    let framed = image.clone().pad(100, 100, Color::BLACK).trim(0);
    assert_eq!(framed.size(), (64, 48));
    assert_eq!(Image::blank(9, 9, Color::BLACK).trim(0).size(), (9, 9));

    let orange: Color = "#f80".parse()?;
    let sky = Image::blank(100, 80, orange).over(&logo, Focus::Top, 0);
    assert_eq!(sky.color(), orange);
    assert_eq!(sky.blurhash().len(), 28);
    assert!(
        sky.placeholder().starts_with("data:image/png;base64,") && sky.placeholder().len() < 1500
    );
    Ok(())
}

/// The one from the makers of BlurHash: black gives this.
#[test]
fn blurhash_of_black() {
    let hash = Image::blank(40, 30, Color::BLACK).blurhash();
    assert!(hash.starts_with("L00000"), "{hash}");
}

#[test]
fn smart_finds_what_is_there() -> Result<()> {
    // Gray, with a face-colored spot on the right.
    let spot = Image::blank(60, 80, Color(224, 172, 140, 255)).round(30);
    let wide = Image::blank(600, 200, Color(120, 125, 130, 255));
    let face = [at(&spot.clone(), 30, 40)];
    let found = wide.clone().over(&spot, Focus::Right, 40).cover(200, 200, Focus::Smart);
    let pixels = found.pixels();
    let count = pixels.chunks_exact(3).filter(|dot| *dot == face[0]).count();
    assert!(count > 60 * 80 * 7 / 10, "{count}: all of it is there");
    // With nothing to see, the middle.
    assert_eq!(wide.cover(200, 200, Focus::Smart).size(), (200, 200));
    Ok(())
}

#[test]
fn as_large_as_it_may_be() -> Result<()> {
    let mut noise = 1u32;
    let pixels = (0..400 * 300 * 3).map(|_| {
        noise = noise.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
        (noise >> 24) as u8
    });
    let image = Image::from_pixels(400, 300, pixels.collect()).unwrap();
    for format in [Format::Webp, Format::Jpeg, Format::Png] {
        let bytes = image.clone().under("20kb", format)?;
        assert!(bytes.len() <= 20 * 1024 && bytes.len() > 8 * 1024, "{format}: {}", bytes.len());
    }
    assert!(image.under("1b", Format::Png).is_err());
    Ok(())
}

#[test]
fn files_that_lie() -> Result<()> {
    // A PNG of a few bytes that says it is 60,000 × 60,000.
    let mut bomb = Image::blank(8, 8, Color::BLACK).png()?;
    bomb[16..24].copy_from_slice(&[0, 0, 234, 96, 0, 0, 234, 96]);
    let crc = {
        let mut crc = u32::MAX;
        for byte in &bomb[12..29] {
            crc ^= u32::from(*byte);
            for _ in 0..8 {
                crc = if crc & 1 == 1 { crc >> 1 ^ 0xEDB8_8320 } else { crc >> 1 };
            }
        }
        !crc
    };
    bomb[29..33].copy_from_slice(&crc.to_be_bytes());
    assert_eq!(Image::open(&bomb).unwrap_err().code_str(), "picture_too_large");
    let photo = photo(1, 64, 32);
    assert_eq!(
        Image::open_within(&photo, &Limits::default().bytes(100)).unwrap_err().status(),
        413
    );
    assert_eq!(
        Image::open_within(&photo, &Limits::default().pixels(100)).unwrap_err().status(),
        413
    );
    for bad in
        [&b""[..], b"hello", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\x89PNG\r\n\x1a\n"]
    {
        assert_eq!(Image::open(bad).unwrap_err().code_str(), "unreadable_picture");
    }
    Ok(())
}

fn broken(file: &[u8]) {
    let small = Limits::default().pixels(100_000);
    let mut noise = 7u32;
    let mut next = |below: usize| {
        noise = noise.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
        (noise >> 8) as usize % below
    };
    for _ in 0..400 {
        let mut bad = file.to_vec();
        for _ in 0..=next(4) {
            let at = next(bad.len());
            bad[at] = next(256) as u8;
        }
        if next(3) == 0 {
            bad.truncate(next(file.len()));
        }
        let _ = Image::open_within(&bad, &small).map(|image| image.fit(8, 8).png());
        let _ = Image::open_moving_within(&bad, &small);
        let _ = Info::read(&bad);
    }
}

/// Broken in thousands of ways: an error or a picture, and never a crash.
#[test]
fn broken_files() -> Result<()> {
    let image = Image::from_pixels(32, 24, corners(32, 24)).unwrap().round(4);
    let mut files = vec![photo(6, 32, 24), moving()];
    for format in [Format::Webp, Format::Png] {
        files.push(image.clone().write(format, 80)?);
    }
    files.push(image.webp_exact()?);
    std::panic::set_hook(Box::new(|_| {}));
    // One thread for each, as this is slow.
    std::thread::scope(|threads| {
        for file in &files {
            threads.spawn(|| broken(file));
        }
    });
    let _ = std::panic::take_hook();
    Ok(())
}

#[test]
fn changes() -> Result<()> {
    let read = |query: &str| query.parse::<Change>();
    let same = read("h=300&fit=cover&w=400&f=webp&x=1")?;
    assert_eq!(same.to_string(), "w=400&h=300&focus=0.500,0.500&f=webp");
    assert_eq!(same.to_string().parse::<Change>()?.to_string(), same.to_string());
    assert_eq!(
        read("w=400&dpr=2&focus=smart&rotate=-90")?.to_string(),
        "w=800&focus=smart&rotate=270"
    );
    assert_eq!(read("")?.to_string(), "");
    for bad in [
        "w=0",
        "w=5000",
        "w=a",
        "q=101",
        "fit=x",
        "f=svg",
        "rotate=45",
        "dpr=9",
        "blur=nan",
        "focus=2,0",
        "dpr=NaN",
    ] {
        assert_eq!(read(bad).unwrap_err().status(), 400, "{bad}");
    }
    let (bytes, format) = read("w=20&rotate=90")?.make(&photo(6, 64, 32))?;
    assert_eq!((Image::open(&bytes)?.size(), format), ((20, 10), Format::Jpeg));
    let (bytes, _) = read("w=20&f=webp")?.make(&moving())?;
    assert!(Info::read(&bytes)?.moving);
    let (bytes, _) = read("w=20&f=jpeg")?.make(&moving())?;
    assert_eq!(Image::open(&bytes)?.size(), (20, 10));
    Ok(())
}
