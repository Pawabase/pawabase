//! The limits a bucket sets on pictures that are changed on request.

use crate::engine::{Error, Result};

/// What pictures of a bucket may be asked for. The defaults hold for what a bucket leaves out.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct PictureLimits {
    pub enabled: bool,
    pub formats: Vec<String>,
    pub auto_format: bool,
    pub max_width: u32,
    pub max_height: u32,
    pub quality: u8,
    pub max_output_bytes: u64,
    pub max_source_bytes: i64,
    pub max_concurrent: usize,
    pub timeout_seconds: u64,
}

impl Default for PictureLimits {
    fn default() -> Self {
        Self {
            enabled: true,
            formats: ["webp", "avif", "jpeg", "png"].map(String::from).to_vec(),
            auto_format: true,
            max_width: 4096,
            max_height: 4096,
            quality: 80,
            max_output_bytes: 10 << 20,
            max_source_bytes: 25 << 20,
            max_concurrent: 4,
            timeout_seconds: 10,
        }
    }
}

impl PictureLimits {
    /// Refuses limits no server could keep to.
    pub fn check(&self) -> Result<()> {
        let fine =
            self.formats.iter().all(|f| ["webp", "avif", "jpeg", "png"].contains(&f.as_str()))
                && (1..=8192).contains(&self.max_width)
                && (1..=8192).contains(&self.max_height)
                && (1..=100).contains(&self.quality)
                && (1..=16).contains(&self.max_concurrent)
                && (1..=30).contains(&self.timeout_seconds)
                && self.max_output_bytes > 0
                && self.max_source_bytes > 0;
        if fine {
            Ok(())
        } else {
            Err(Error::invalid(
                "A limit for pictures is out of range: sides up to 8192, quality \
                 1 to 100, 1 to 16 at once, 1 to 30 seconds.",
            ))
        }
    }
}
