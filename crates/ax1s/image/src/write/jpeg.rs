//! JPEG.

use super::failed;
use crate::{Color, Image};
use ax1s_core::{OrError, Result};
use jpeg_encoder::{ColorType, Encoder};

impl Image {
    /// Writes a JPEG, on white if something can be seen through it. It shows at once, and gets
    /// clearer while it loads (progressive).
    pub fn jpeg(self, quality: u8) -> Result<Vec<u8>> {
        let image = self.settle().on(Color::WHITE);
        let pixels = image.first();
        let side = |n: u32| u16::try_from(n).or_invalid("This picture is too large for a JPEG.");
        let (w, h) = (side(pixels.width())?, side(pixels.height())?);
        let mut out = Vec::with_capacity(pixels.as_bytes().len() / 12);
        let mut encoder = Encoder::new(&mut out, quality.clamp(1, 100));
        encoder.set_progressive(true);
        encoder.set_optimized_huffman_tables(true);
        encoder.encode(pixels.as_bytes(), w, h, ColorType::Rgb).map_err(failed)?;
        Ok(out)
    }
}
