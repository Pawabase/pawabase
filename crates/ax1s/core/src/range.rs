//! A part of something long, as HTTP asks for it.

use std::{
    fmt,
    ops::{Range, RangeFrom, RangeInclusive, RangeTo},
};

/// A part of a file: `0..100`, `100..`, or [`ByteRange::Last`] so many bytes.
///
/// ```
/// use ax1s_core::ByteRange;
///
/// let range = ByteRange::parse("bytes=100-199").unwrap();
/// assert_eq!(range, (100..200).into());
/// assert_eq!(range.within(150), Some(100..150));
/// assert_eq!(ByteRange::Last(10).within(150), Some(140..150));
/// assert_eq!(range.within(50), None);
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ByteRange {
    /// From here to the end.
    From(u64),
    /// From the first to the last, both of them included.
    Between(u64, u64),
    /// So many at the end.
    Last(u64),
}

impl ByteRange {
    /// Reads a `Range` header. Nothing when it is not understood, or asks for several parts:
    /// the answer is then the whole, as HTTP allows.
    pub fn parse(header: &str) -> Option<Self> {
        let (unit, range) = header.trim().split_once('=')?;
        let (first, last) = range.trim().split_once('-')?;
        if !unit.eq_ignore_ascii_case("bytes") {
            return None;
        }
        let number = |text: &str| {
            let digits = !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit());
            digits.then(|| text.parse::<u64>().ok()).flatten()
        };
        match (first, last) {
            ("", last) => number(last).map(Self::Last),
            (first, "") => number(first).map(Self::From),
            (first, last) => {
                let (first, last) = (number(first)?, number(last)?);
                (first <= last).then_some(Self::Between(first, last))
            }
        }
    }

    /// Which bytes these are of something this long. Nothing when there are none.
    pub fn within(self, size: u64) -> Option<Range<u64>> {
        let range = match self {
            Self::From(first) => first..size,
            Self::Between(first, last) => first..last.saturating_add(1).min(size),
            Self::Last(count) => size.saturating_sub(count)..size,
        };
        (range.start < range.end).then_some(range)
    }
}

/// As a `Range` header.
impl fmt::Display for ByteRange {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::From(first) => write!(f, "bytes={first}-"),
            Self::Between(first, last) => write!(f, "bytes={first}-{last}"),
            Self::Last(count) => write!(f, "bytes=-{count}"),
        }
    }
}

impl From<Range<u64>> for ByteRange {
    fn from(range: Range<u64>) -> Self {
        // An empty one stays empty.
        if range.end <= range.start {
            Self::Last(0)
        } else {
            Self::Between(range.start, range.end - 1)
        }
    }
}

impl From<RangeInclusive<u64>> for ByteRange {
    fn from(range: RangeInclusive<u64>) -> Self {
        if range.is_empty() { Self::Last(0) } else { Self::Between(*range.start(), *range.end()) }
    }
}

impl From<RangeFrom<u64>> for ByteRange {
    fn from(range: RangeFrom<u64>) -> Self {
        Self::From(range.start)
    }
}

impl From<RangeTo<u64>> for ByteRange {
    fn from(range: RangeTo<u64>) -> Self {
        (0..range.end).into()
    }
}
