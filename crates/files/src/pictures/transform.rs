//! What someone wants done to a picture, read from the address.

use std::collections::HashMap;

use kernel::{Error, Result};

use crate::pictures::LONGEST_SIDE;

/// How a picture meets the box it was asked for: whole inside it, filling it with the edges cut,
/// or stretched.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) enum Fit {
    Contain,
    Cover,
    Fill,
}

/// What the result is written as. `Auto` picks WebP for browsers that take it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) enum Format {
    Webp,
    Avif,
    Jpeg,
    Png,
    Auto,
}

/// What to do to a picture. Its debug text is part of the cache's key, so a new field gives new
/// results by itself.
#[derive(Clone, Debug, PartialEq)]
pub struct Transform {
    pub(crate) width: Option<u32>,
    pub(crate) height: Option<u32>,
    pub(crate) fit: Fit,
    pub(crate) format: Option<Format>,
    pub(crate) quality: u8,
    /// Whether it was asked for, or is the bucket's own.
    pub(crate) chosen: bool,
    pub(crate) rotate: u32,
}

impl Transform {
    /// Reads the query. Nothing when the address asks for the file as it is.
    pub fn read(query: &HashMap<String, String>) -> Result<Option<Self>> {
        let get = |long: &str, short: &str| {
            query
                .get(long)
                .or_else(|| query.get(short))
                .map(|v| v.trim().to_ascii_lowercase())
                .filter(|v| !v.is_empty())
        };
        let number = |long: &str, short: &str, least: u32, most: u32| -> Result<Option<u32>> {
            let Some(text) = get(long, short) else {
                return Ok(None);
            };
            text.parse::<f64>()
                .ok()
                .filter(|n| *n >= least as f64 && *n <= most as f64)
                .map(|n| Some(n.round() as u32))
                .ok_or_else(|| Error::invalid(format!("\"{long}\" goes from {least} to {most}.")))
        };
        let (width, height, quality) = (
            number("width", "w", 1, LONGEST_SIDE)?,
            number("height", "h", 1, LONGEST_SIDE)?,
            number("quality", "q", 1, 100)?,
        );
        let rotate = match get("rotate", "rotate") {
            None => None,
            Some(r) => Some(
                r.parse::<i32>()
                    .ok()
                    .filter(|r| r % 90 == 0)
                    .map(|r| r.rem_euclid(360) as u32)
                    .ok_or_else(|| Error::invalid("\"rotate\" is 90, 180 or 270."))?,
            ),
        };
        let fit = match get("fit", "fit").as_deref() {
            None => None,
            Some("contain") => Some(Fit::Contain),
            Some("cover") => Some(Fit::Cover),
            Some("fill") => Some(Fit::Fill),
            _ => return Err(Error::invalid("\"fit\" is contain, cover or fill.")),
        };
        let format = match get("format", "f").as_deref() {
            None => None,
            Some("webp") => Some(Format::Webp),
            Some("avif") => Some(Format::Avif),
            Some("jpeg" | "jpg") => Some(Format::Jpeg),
            Some("png") => Some(Format::Png),
            Some("auto") => Some(Format::Auto),
            _ => {
                return Err(Error::invalid(
                    "\"format\" is webp, avif, jpeg, png or auto.",
                ));
            }
        };
        if (width, height, quality, rotate, fit, format) == (None, None, None, None, None, None) {
            return Ok(None);
        }
        Ok(Some(Self {
            width,
            height,
            fit: fit.unwrap_or(Fit::Contain),
            format,
            quality: quality.unwrap_or(80) as u8,
            chosen: quality.is_some(),
            rotate: rotate.unwrap_or(0),
        }))
    }

    /// The size of the result of a picture this large.
    pub(crate) fn size(&self, w: u32, h: u32) -> (u32, u32) {
        let (fw, fh) = (w as f64, h as f64);
        let round = |n: f64| (n.round() as u32).clamp(1, LONGEST_SIDE);
        // a picture larger than any result can be is made smaller even when no size was asked for
        let most = LONGEST_SIDE as f64;
        match (self.width, self.height, self.fit) {
            (Some(w), Some(h), Fit::Cover | Fit::Fill) => (w, h),
            (w, h, _) => {
                let by = (w.map_or(most, f64::from) / fw)
                    .min(h.map_or(most, f64::from) / fh)
                    .min(1.0);
                (round(fw * by), round(fh * by))
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn wish(query: &str) -> Result<Option<Transform>> {
        Transform::read(
            &query
                .split('&')
                .filter_map(|p| p.split_once('='))
                .map(|(k, v)| (k.into(), v.into()))
                .collect(),
        )
    }
    #[test]
    fn sizes() {
        for (asked, of, made) in [
            ("w=100", (200, 100), (100, 50)),
            ("width=400", (200, 100), (200, 100)),
            ("w=50&h=50", (200, 100), (50, 25)),
            ("w=50&h=50&fit=cover", (200, 100), (50, 50)),
            ("w=300&h=10&fit=fill", (200, 100), (300, 10)),
            ("q=5", (8000, 2), (4096, 1)),
            ("h=1&fit=cover", (5000, 1000), (5, 1)),
        ] {
            assert_eq!(
                wish(asked).unwrap().unwrap().size(of.0, of.1),
                made,
                "{asked}"
            );
        }
        for bad in [
            "w=0",
            "w=5000",
            "h=-1",
            "w=x",
            "q=101",
            "rotate=45",
            "fit=round",
            "format=exe",
            "w=NaN",
        ] {
            assert!(wish(bad).is_err(), "{bad}");
        }
        assert!(wish("download=1").unwrap().is_none());
    }
}
