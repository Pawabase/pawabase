//! Colors.

use ax1s_core::{Error, Result};
use std::{fmt, str::FromStr};

/// A color: red, green, blue, and how much of it covers what is behind it.
///
/// ```
/// use ax1s_image::Color;
/// let orange: Color = "#ff8800".parse()?;
/// assert_eq!(orange, Color(255, 136, 0, 255));
/// assert_eq!(orange.to_string(), "#ff8800");
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Color(pub u8, pub u8, pub u8, pub u8);

impl Color {
    /// White.
    pub const WHITE: Self = Self(255, 255, 255, 255);
    /// Black.
    pub const BLACK: Self = Self(0, 0, 0, 255);
    /// Nothing.
    pub const CLEAR: Self = Self(0, 0, 0, 0);
}

/// `#f80`, `#ff8800` or `#ff880080`, with or without the `#`.
impl FromStr for Color {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self> {
        let hex = text.trim_start_matches('#');
        let digits: Option<Vec<u8>> = hex
            .chars()
            .map(|c| c.to_digit(16).and_then(|digit| u8::try_from(digit).ok()))
            .collect();
        match digits.as_deref() {
            Some(&[r, g, b]) => Ok(Self(r * 17, g * 17, b * 17, 255)),
            Some(&[a, b, c, d, e, f]) => Ok(Self(a << 4 | b, c << 4 | d, e << 4 | f, 255)),
            Some(&[a, b, c, d, e, f, g, h]) => {
                Ok(Self(a << 4 | b, c << 4 | d, e << 4 | f, g << 4 | h))
            }
            _ => Err(Error::invalid("A color is written as #ff8800.")),
        }
    }
}

impl fmt::Display for Color {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let Self(r, g, b, a) = self;
        write!(f, "#{r:02x}{g:02x}{b:02x}")?;
        if *a < 255 { write!(f, "{a:02x}") } else { Ok(()) }
    }
}
