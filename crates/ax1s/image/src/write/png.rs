//! PNG.

use super::failed;
use crate::Image;
use ::image::{
    ImageEncoder,
    codecs::png::{CompressionType, FilterType, PngEncoder},
};
use ax1s_core::Result;

impl Image {
    /// Writes a PNG, with every detail.
    pub fn png(self) -> Result<Vec<u8>> {
        let image = self.settle();
        let pixels = image.first();
        let mut out = Vec::new();
        PngEncoder::new_with_quality(&mut out, CompressionType::Default, FilterType::Adaptive)
            .write_image(pixels.as_bytes(), pixels.width(), pixels.height(), pixels.color().into())
            .map_err(failed)?;
        Ok(out)
    }
}
