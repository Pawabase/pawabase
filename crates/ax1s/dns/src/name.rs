//! Names as text, and as the bytes that travel.

use crate::{Error, Result};
use std::{fmt::Write, net::IpAddr};

/// The most bytes a name takes in a message.
pub(crate) const LONGEST_NAME: usize = 255;
/// The most bytes between two dots.
const LONGEST_LABEL: usize = 63;

/// The bytes of a name: each label after its length, and a zero at the end. In lower case.
pub(crate) fn to_wire(text: &str) -> Result<Vec<u8>> {
    // Every byte takes at most four letters, as in `\000`.
    if text.len() > LONGEST_NAME * 4 {
        return Err(Error::invalid("This is not a DNS name: it is too long."));
    }
    let bad = |why: &str| Error::invalid(format!("{text:?} is not a DNS name: {why}"));
    if text == "." {
        return Ok(vec![0]);
    }
    let mut wire = Vec::with_capacity(text.len() + 2);
    wire.push(0);
    let mut start = 0;
    let mut bytes = text.bytes();
    while let Some(byte) = bytes.next() {
        let byte = match byte {
            b'.' => {
                end_label(&mut wire, start).map_err(bad)?;
                start = wire.len();
                wire.push(0);
                continue;
            }
            b'\\' => escaped(&mut bytes).ok_or_else(|| bad("the \\ in it is not complete."))?,
            b'!'..=b'~' => byte,
            0x80.. => return Err(bad("write other alphabets in their xn-- form.")),
            _ => return Err(bad("it has a space or a control character.")),
        };
        wire.push(byte.to_ascii_lowercase());
    }
    // After a dot at the end, the open label is already the closing zero.
    if start == 0 || wire.len() > start + 1 {
        end_label(&mut wire, start).map_err(bad)?;
        wire.push(0);
    }
    if wire.len() > LONGEST_NAME {
        return Err(bad("it is too long."));
    }
    Ok(wire)
}

fn end_label(wire: &mut [u8], start: usize) -> Result<(), &'static str> {
    match wire.len() - start - 1 {
        0 => Err("a part of it is empty."),
        length @ 1..=LONGEST_LABEL => {
            wire[start] = length as u8;
            Ok(())
        }
        _ => Err("a part of it is longer than 63 letters."),
    }
}

/// What follows a backslash: three digits, or the character itself.
fn escaped(bytes: &mut std::str::Bytes<'_>) -> Option<u8> {
    let first = bytes.next()?;
    if !first.is_ascii_digit() {
        return first.is_ascii_graphic().then_some(first);
    }
    let mut number = u32::from(first - b'0');
    for _ in 0..2 {
        let digit = bytes.next().filter(u8::is_ascii_digit)?;
        number = number * 10 + u32::from(digit - b'0');
    }
    u8::try_from(number).ok()
}

/// Adds a label to a name in text.
pub(crate) fn push_label(text: &mut String, label: &[u8]) {
    if !text.is_empty() {
        text.push('.');
    }
    for byte in label {
        match byte.to_ascii_lowercase() {
            special @ (b'.' | b'\\') => {
                text.push('\\');
                text.push(char::from(special));
            }
            plain @ b'!'..=b'~' => text.push(char::from(plain)),
            other => {
                // Writing to a String cannot fail.
                let _ = write!(text, "\\{other:03}");
            }
        }
    }
}

/// The name the way this package writes it, or an error when it is not one.
pub(crate) fn clean(text: &str) -> Result<String> {
    let wire = to_wire(text)?;
    let mut rest = wire.as_slice();
    let mut name = String::with_capacity(text.len());
    while let [length @ 1..=255, tail @ ..] = rest {
        let (label, after) = tail.split_at(usize::from(*length));
        push_label(&mut name, label);
        rest = after;
    }
    Ok(if name.is_empty() { ".".into() } else { name })
}

/// The name without its first label: `example.com` for `www.example.com`. The root has none.
pub(crate) fn parent(name: &str) -> Option<&str> {
    if name == "." {
        return None;
    }
    let mut bytes = name.bytes().enumerate();
    while let Some((at, byte)) = bytes.next() {
        match byte {
            b'\\' => {
                bytes.next();
            }
            b'.' => return Some(&name[at + 1..]),
            _ => {}
        }
    }
    Some(".")
}

/// The name itself, then each name above it, up to the root.
pub(crate) fn upwards(name: &str) -> impl Iterator<Item = &str> {
    std::iter::successors(Some(name), |name| parent(name))
}

/// Whether `name` is `zone`, or below it.
pub(crate) fn is_within(name: &str, zone: &str) -> bool {
    upwards(name).any(|above| above == zone)
}

/// The name under which an address keeps its [`PTR`](crate::Kind::Ptr) record.
///
/// ```
/// let name = ax1s_dns::reverse_name([203, 0, 113, 10].into());
/// assert_eq!(name, "10.113.0.203.in-addr.arpa");
/// ```
pub fn reverse_name(ip: IpAddr) -> String {
    let mut name = String::with_capacity(72);
    match ip.to_canonical() {
        IpAddr::V4(ip) => {
            for part in ip.octets().iter().rev() {
                let _ = write!(name, "{part}.");
            }
            name.push_str("in-addr.arpa");
        }
        IpAddr::V6(ip) => {
            for part in ip.octets().iter().rev() {
                let _ = write!(name, "{:x}.{:x}.", part & 15, part >> 4);
            }
            name.push_str("ip6.arpa");
        }
    }
    name
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_cleaned_and_checked() {
        for (text, name) in [
            ("Example.COM.", "example.com"),
            (".", "."),
            ("_a.b-c", "_a.b-c"),
            (r"a\.b.c", r"a\.b.c"),
            (r"\065\032.x", r"a\032.x"),
        ] {
            assert_eq!(clean(text).unwrap(), name);
        }
        let label = "a".repeat(63);
        let long = [label.as_str(); 4].join(".");
        assert!(clean(&label).is_ok() && clean(&long[..253]).is_ok());
        let (longer_label, longer_name) = ("a".repeat(64), &long[..254]);
        for text in [
            "",
            "..",
            ".a",
            "a..b",
            "a b",
            "bücher.de",
            r"a\",
            r"a\25",
            r"\256",
            &longer_label,
            longer_name,
        ] {
            assert!(clean(text).is_err(), "{text}");
        }
    }

    #[test]
    fn a_dot_inside_a_label_does_not_cut_it() {
        assert_eq!(parent(r"a\.example.com"), Some("com"));
        assert!(is_within("example.com", "example.com") && is_within("a.b.com", "."));
        assert!(!is_within(r"a\.example.com", "example.com"));
        assert!(!is_within("badexample.com", "example.com"));
    }

    #[test]
    fn addresses_are_turned_around() {
        let name = reverse_name("2001:db8::1".parse().unwrap());
        assert!(name.starts_with("1.0.0.0.") && name.ends_with(".8.b.d.0.1.0.0.2.ip6.arpa"));
        assert_eq!(
            reverse_name("::ffff:10.0.0.1".parse().unwrap()),
            "1.0.0.10.in-addr.arpa"
        );
    }
}
