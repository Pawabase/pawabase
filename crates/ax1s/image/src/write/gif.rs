//! GIF.

use super::failed;
use crate::Image;
use ::image::{
    Delay, Frame,
    codecs::gif::{GifEncoder, Repeat},
};
use ax1s_core::Result;
use std::{sync::Arc, time::Duration};

impl Image {
    /// Writes a GIF, with everything that moves. It has 256 colors, and is much larger than WebP.
    pub fn gif(self) -> Result<Vec<u8>> {
        let image = self.settle();
        let mut out = Vec::new();
        let mut encoder = GifEncoder::new_with_speed(&mut out, 10);
        if image.frames() > 1 {
            encoder.set_repeat(Repeat::Infinite).map_err(failed)?;
        }
        for frame in Arc::unwrap_or_clone(image.frames) {
            let shown = Delay::from_saturating_duration(frame.shown.min(Duration::from_secs(600)));
            let frame = Frame::from_parts(frame.pixels.into_rgba8(), 0, 0, shown);
            encoder.encode_frame(frame).map_err(failed)?;
        }
        drop(encoder);
        Ok(out)
    }
}
