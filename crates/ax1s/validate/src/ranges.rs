//! Ranges, and how to say them.

use std::{
    borrow::Cow,
    fmt::Display,
    ops::{Bound, Range, RangeBounds, RangeFrom, RangeInclusive, RangeToInclusive},
};

/// How long something may be: `6`, `2..=50`, `1..`, `..=5` or `0..10`.
pub trait Lengths {
    /// The shortest and the longest that are right.
    fn limits(self) -> (usize, usize);
}

impl Lengths for usize {
    fn limits(self) -> (usize, usize) {
        (self, self)
    }
}

macro_rules! lengths {
    ($($range:ty),*) => {
        $(impl Lengths for $range {
            fn limits(self) -> (usize, usize) {
                let least = match self.start_bound() {
                    Bound::Included(n) => *n,
                    Bound::Excluded(n) => n.saturating_add(1),
                    Bound::Unbounded => 0,
                };
                let most = match self.end_bound() {
                    Bound::Included(n) => *n,
                    Bound::Excluded(n) => n.saturating_sub(1),
                    Bound::Unbounded => usize::MAX,
                };
                (least, most)
            }
        })*
    };
}
lengths!(
    Range<usize>,
    RangeInclusive<usize>,
    RangeFrom<usize>,
    RangeToInclusive<usize>
);

/// `Must be 2 to 50 characters.` or `Must have at least 1 item.`
pub(crate) fn say_length((least, most): (usize, usize), characters: bool) -> Cow<'static, str> {
    let (verb, thing) = if characters {
        ("be", "character")
    } else {
        ("have", "item")
    };
    let (amount, last) = match (least, most) {
        (least, most) if least == most => (format!("exactly {least}"), least),
        (least, usize::MAX) => (format!("at least {least}"), least),
        (0, most) => (format!("at most {most}"), most),
        (least, most) => (format!("{least} to {most}"), most),
    };
    let s = if last == 1 { "" } else { "s" };
    format!("Must {verb} {amount} {thing}{s}.").into()
}

/// `Must be 18 to 120.` or `Must be more than 0 and less than 1.`
pub(crate) fn say_range<N: Display>(range: &impl RangeBounds<N>) -> Cow<'static, str> {
    let start = match range.start_bound() {
        Bound::Included(n) => Some(format!("at least {n}")),
        Bound::Excluded(n) => Some(format!("more than {n}")),
        Bound::Unbounded => None,
    };
    let end = match range.end_bound() {
        Bound::Included(n) => Some(format!("at most {n}")),
        Bound::Excluded(n) => Some(format!("less than {n}")),
        Bound::Unbounded => None,
    };
    match (range.start_bound(), range.end_bound(), start, end) {
        (Bound::Included(from), Bound::Included(to), ..) => format!("Must be {from} to {to}."),
        (_, _, Some(start), Some(end)) => format!("Must be {start} and {end}."),
        (_, _, Some(one), None) | (_, _, None, Some(one)) => format!("Must be {one}."),
        _ => "This is not a number.".into(),
    }
    .into()
}
