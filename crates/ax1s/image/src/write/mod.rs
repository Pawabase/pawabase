//! Writing pictures.

#[cfg(feature = "avif")]
mod avif;
mod gif;
mod jpeg;
mod png;
mod webp;

use crate::Image;
use ::image::ImageFormat;
use ax1s_core::{Error, IntoSize, Result};
use std::{fmt, str::FromStr};

/// What a picture is written as.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum Format {
    /// Small, quick to make, and in every browser since 2020. The best for most.
    Webp,
    /// The smallest, and slow to make. Needs the feature `avif`.
    Avif,
    /// For photos, everywhere. Nothing can be seen through it.
    Jpeg,
    /// Every detail, for drawings and logos. Large for photos.
    Png,
    /// For what moves, in old programs.
    Gif,
}

impl Format {
    /// `image/webp`
    pub fn content_type(self) -> &'static str {
        match self {
            Self::Webp => "image/webp",
            Self::Avif => "image/avif",
            Self::Jpeg => "image/jpeg",
            Self::Png => "image/png",
            Self::Gif => "image/gif",
        }
    }

    /// `webp`, for the end of a file's name.
    pub fn extension(self) -> &'static str {
        match self {
            Self::Jpeg => "jpg",
            _ => &self.content_type()["image/".len()..],
        }
    }

    /// Good without thinking about it. The same number means something else in each format.
    pub fn quality(self) -> u8 {
        match self {
            Self::Avif => 60,
            _ => 80,
        }
    }

    pub(crate) fn of(format: ImageFormat) -> Option<Self> {
        match format {
            ImageFormat::WebP => Some(Self::Webp),
            ImageFormat::Avif => Some(Self::Avif),
            ImageFormat::Jpeg => Some(Self::Jpeg),
            ImageFormat::Png => Some(Self::Png),
            ImageFormat::Gif => Some(Self::Gif),
            _ => None,
        }
    }
}

impl fmt::Display for Format {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.content_type()["image/".len()..])
    }
}

impl FromStr for Format {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self> {
        Ok(match text {
            "webp" => Self::Webp,
            "avif" => Self::Avif,
            "jpeg" | "jpg" => Self::Jpeg,
            "png" => Self::Png,
            "gif" => Self::Gif,
            _ => return Err(Error::invalid("\"format\" is webp, avif, jpeg, png or gif.")),
        })
    }
}

pub(crate) fn failed(error: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> Error {
    Error::internal("The picture could not be written.").because(error)
}

impl Image {
    /// Writes it in any format. `quality` goes from 1 to 100, and counts for WebP, AVIF and JPEG.
    pub fn write(self, format: Format, quality: u8) -> Result<Vec<u8>> {
        match format {
            Format::Webp => self.webp(quality),
            Format::Jpeg => self.jpeg(quality),
            Format::Png => self.png(),
            Format::Gif => self.gif(),
            #[cfg(feature = "avif")]
            Format::Avif => self.avif(quality),
            #[cfg(not(feature = "avif"))]
            Format::Avif => Err(Error::invalid("AVIF is not made here.").code("format_not_made")),
        }
    }

    /// Writes it as good as it can be in this many bytes. When it still is too large with a low
    /// quality, it gets smaller too.
    ///
    /// ```
    /// use ax1s_image::{Format, Image};
    /// # let photo = Image::blank(900, 600, "#ff8800".parse()?);
    /// let bytes = photo.under("100kb", Format::Webp)?;
    /// assert!(bytes.len() <= 100 * 1024);
    /// # ax1s_core::Result::<()>::Ok(())
    /// ```
    #[track_caller]
    pub fn under(self, most: impl IntoSize, format: Format) -> Result<Vec<u8>> {
        self.within(most.into_size(), format)
    }

    fn within(self, most: usize, format: Format) -> Result<Vec<u8>> {
        let mut image = self.settle();
        loop {
            let (mut low, mut high, mut best) = (30, 90, None);
            // PNG and GIF know no quality.
            if matches!(format, Format::Png | Format::Gif) {
                low = high;
            }
            while low <= high {
                let quality = (low + high) / 2;
                let bytes = image.clone().write(format, quality)?;
                if bytes.len() <= most {
                    best = Some(bytes);
                    low = quality + 1;
                } else {
                    high = quality - 1;
                }
                // Nearer than this, nobody sees it.
                if high.saturating_sub(low) < 3 && best.is_some() {
                    break;
                }
            }
            if let Some(bytes) = best {
                return Ok(bytes);
            }
            let (w, h) = image.size();
            if w.max(h) <= 16 {
                return Err(Error::invalid("No picture is that small."));
            }
            image = image.fit((w * 3 / 4).max(1), (h * 3 / 4).max(1));
        }
    }
}
