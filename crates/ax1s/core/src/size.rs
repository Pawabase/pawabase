//! Sizes the way you say them: `"512b"`, `"64kb"`, `"5mb"`, `"1gb"`. One kb is 1024 bytes.

use crate::{Error, Result};

/// A number of bytes, or a text such as `"5mb"` written in your code.
pub trait IntoSize {
    /// # Panics
    /// When a text in the code is not a size.
    fn into_size(self) -> usize;
}

impl IntoSize for usize {
    fn into_size(self) -> usize {
        self
    }
}

impl IntoSize for &'static str {
    #[track_caller]
    fn into_size(self) -> usize {
        match parse(self) {
            Ok(size) => size,
            Err(error) => panic!("{error}"),
        }
    }
}

/// Reads a size.
///
/// ```
/// assert_eq!(ax1s_core::size::parse("5mb").unwrap(), 5 * 1024 * 1024);
/// ```
pub fn parse(text: &str) -> Result<usize> {
    read(&text.trim().to_ascii_lowercase()).ok_or_else(|| {
        Error::invalid(format!("{text:?} is not a size. Write it as \"64kb\", \"5mb\" or \"1gb\"."))
    })
}

fn read(text: &str) -> Option<usize> {
    let end = text.find(|c: char| !c.is_ascii_digit())?;
    let number: usize = text[..end].parse().ok()?;
    let unit: usize = match text[end..].trim_start() {
        "b" => 1,
        "kb" => 1 << 10,
        "mb" => 1 << 20,
        "gb" => 1 << 30,
        _ => return None,
    };
    number.checked_mul(unit)
}
