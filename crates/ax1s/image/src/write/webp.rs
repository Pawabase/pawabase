//! WebP.

use super::failed;
use crate::Image;
use ax1s_core::Result;

impl Image {
    /// Writes a WebP, with everything that moves. 80 looks as the original does, 60 is small.
    ///
    /// Without the feature `webp`, it keeps every detail, whatever the quality, and does not move.
    pub fn webp(self, quality: u8) -> Result<Vec<u8>> {
        #[cfg(not(feature = "webp"))]
        {
            let _ = quality;
            self.webp_exact()
        }
        #[cfg(feature = "webp")]
        lossy::write(&self.settle(), f32::from(quality.clamp(1, 100)))
    }

    /// Writes a WebP with every detail: a smaller PNG.
    pub fn webp_exact(self) -> Result<Vec<u8>> {
        use ::image::{ImageEncoder, codecs::webp::WebPEncoder};
        let image = self.settle();
        let pixels = image.first();
        let mut out = Vec::new();
        WebPEncoder::new_lossless(&mut out)
            .write_image(pixels.as_bytes(), pixels.width(), pixels.height(), pixels.color().into())
            .map_err(failed)?;
        Ok(out)
    }
}

#[cfg(feature = "webp")]
mod lossy {
    use super::*;
    use ::webp::{AnimEncoder, AnimFrame, Encoder, PixelLayout, WebPConfig};

    pub fn write(image: &Image, quality: f32) -> Result<Vec<u8>> {
        let layout = if image.is_clear() { PixelLayout::Rgba } else { PixelLayout::Rgb };
        let mut config =
            WebPConfig::new().map_err(|()| failed("libwebp is not the one it was built for"))?;
        config.quality = quality;
        config.alpha_quality = 90;
        // 4 is what libwebp starts with; 3 is a third faster, and hardly larger.
        config.method = 3;
        let (w, h) = image.size();
        if image.frames() == 1 {
            let encoder = Encoder::new(image.first().as_bytes(), layout, w, h);
            let bytes = encoder.encode_advanced(&config);
            return bytes.map(|bytes| bytes.to_vec()).map_err(|why| failed(format!("{why:?}")));
        }
        config.method = 2;
        let mut encoder = AnimEncoder::new(w, h, &config);
        encoder.set_loop_count(0);
        let mut time = 0i32;
        for frame in image.frames.iter() {
            encoder.add_frame(AnimFrame::new(frame.pixels.as_bytes(), layout, w, h, time, None));
            let shown = i32::try_from(frame.shown.as_millis()).unwrap_or(i32::MAX);
            // Browsers slow down what is shown for less.
            time = time.saturating_add(shown.max(10));
        }
        let bytes = encoder.try_encode().map_err(|why| failed(format!("{why:?}")))?;
        Ok(bytes.to_vec())
    }
}
