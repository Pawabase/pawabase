//! AVIF.

use super::failed;
use crate::Image;
use ::image::{ImageEncoder, codecs::avif::AvifEncoder};
use ax1s_core::Result;

impl Image {
    /// Writes an AVIF. It is the smallest, and takes many times as long as WebP: keep the result.
    pub fn avif(self, quality: u8) -> Result<Vec<u8>> {
        let image = self.settle();
        let pixels = image.first();
        let mut out = Vec::new();
        // One thread: there are as many pictures at once as there are processors already.
        AvifEncoder::new_with_speed_quality(&mut out, 8, quality.clamp(1, 100))
            .with_num_threads(Some(1))
            .write_image(pixels.as_bytes(), pixels.width(), pixels.height(), pixels.color().into())
            .map_err(failed)?;
        Ok(out)
    }
}
