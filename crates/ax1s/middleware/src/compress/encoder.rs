//! Gzip and brotli behind one door.

use flate2::write::GzEncoder;
use std::io::{Result, Write};

/// Bytes go in with `write`, and come out with `take`.
pub(super) enum Encoder {
    Gzip(Box<GzEncoder<Vec<u8>>>),
    Brotli(Box<brotli::CompressorWriter<Vec<u8>>>),
}

/// Brotli looks back this far (2^19 bytes). More takes more memory for each answer being sent.
const WINDOW: u32 = 19;
const BUFFER: usize = 4096;

impl Encoder {
    pub(super) fn gzip(level: u32) -> Self {
        Self::Gzip(Box::new(GzEncoder::new(
            Vec::new(),
            flate2::Compression::new(level),
        )))
    }

    pub(super) fn brotli(quality: u32) -> Self {
        let writer = brotli::CompressorWriter::new(Vec::new(), BUFFER, quality, WINDOW);
        Self::Brotli(Box::new(writer))
    }

    pub(super) fn write(&mut self, bytes: &[u8]) -> Result<()> {
        match self {
            Self::Gzip(gzip) => gzip.write_all(bytes),
            Self::Brotli(brotli) => brotli.write_all(bytes),
        }
    }

    /// Everything written so far can be read by the caller after this.
    pub(super) fn flush(&mut self) -> Result<()> {
        match self {
            Self::Gzip(gzip) => gzip.flush(),
            Self::Brotli(brotli) => brotli.flush(),
        }
    }

    /// What is ready, if it is at least this much.
    pub(super) fn take(&mut self, least: usize) -> Option<Vec<u8>> {
        let ready = match self {
            Self::Gzip(gzip) => gzip.get_mut(),
            Self::Brotli(brotli) => brotli.get_mut(),
        };
        (ready.len() >= least).then(|| std::mem::take(ready))
    }

    /// The end, with all that was not taken.
    pub(super) fn finish(self) -> Result<Vec<u8>> {
        match self {
            Self::Gzip(gzip) => gzip.finish(),
            Self::Brotli(brotli) => Ok(brotli.into_inner()),
        }
    }
}
