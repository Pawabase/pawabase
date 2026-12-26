//! What a bucket and a file may be called.

use kernel::{Error, Result};

pub fn bucket(name: &str) -> Result<()> {
    let fits = (2..=63).contains(&name.len()) && name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"-_".contains(&b)) && name.as_bytes()[0].is_ascii_alphanumeric();
    if fits { Ok(()) } else { Err(Error::invalid("A bucket's name is 2 to 63 small letters, numbers, - and _.")) }
}
/// The bytes are not kept under this name, so it can reach nothing on the disk; it still has to mean one thing everywhere it is written.
pub fn file(name: &str) -> Result<()> {
    let bad = |why: &str| Err(Error::invalid(format!("A file cannot have this name: {why}.")).code("invalid_name"));
    if name.is_empty() { return bad("it is empty"); }
    if name.len() > 1024 { return bad("it is longer than 1024 bytes"); }
    if name.chars().any(|c| c.is_control() || c == '\\') { return bad("it has characters no address can hold"); }
    if name.split('/').any(|part| matches!(part, "" | "." | "..")) { return bad("a part of it is empty, . or .."); }
    Ok(())
}
/// The last part, for saving it.
pub fn last(name: &str) -> &str { name.rsplit('/').next().unwrap_or(name) }
/// As it stands in an address: each part encoded, the slashes kept.
pub fn encode(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    for b in name.bytes() { if b.is_ascii_alphanumeric() || b"-_.~/".contains(&b) { out.push(b as char) } else { out.push_str(&format!("%{b:02X}")) } }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names() {
        for good in ["a", "u1/me.png", "a b/ü.txt", "..a", "a/...", "pawabase.folder"] { assert!(file(good).is_ok(), "{good}"); }
        for bad in ["", "/a", "a/", "a//b", ".", "..", "../a", "a/../b", "a/./b", "a\\b", "a\0", "a\nb"] { assert!(file(bad).is_err(), "{bad:?}"); }
        assert!(file(&"x".repeat(1025)).is_err());
        assert_eq!(encode("a b/ü?.txt"), "a%20b/%C3%BC%3F.txt");
        for bad in ["", "a", "A1", "-a", "a/b", "a.b"] { assert!(bucket(bad).is_err(), "{bad}"); }
    }
}
