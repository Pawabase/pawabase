//! What a file is, judged by how it begins.
//!
//! What the sender says counts only where the bytes cannot tell. Otherwise a page of HTML sent
//! as `image/png` could be opened on our address and run its script there.

/// How many bytes of a file are looked at.

pub const HEAD_BYTES: usize = 512;

/// The type of a file nothing is known about.
pub const UNKNOWN_TYPE: &str = "application/octet-stream";

/// The type these first bytes give away, or nothing.
pub fn sniff(head: &[u8]) -> Option<&'static str> {
    let at = |from: usize, what: &[u8]| head.get(from..from + what.len()) == Some(what);
    let starts = |what: &[u8]| head.starts_with(what);
    Some(match () {
        _ if starts(b"\x89PNG\r\n\x1a\n") => "image/png",
        _ if starts(b"\xff\xd8\xff") => "image/jpeg",
        _ if starts(b"GIF87a") || starts(b"GIF89a") => "image/gif",
        _ if starts(b"RIFF") && at(8, b"WEBP") => "image/webp",
        _ if starts(b"RIFF") && at(8, b"WAVE") => "audio/wav",
        _ if starts(b"BM") && at(6, &[0, 0, 0, 0]) => "image/bmp",
        _ if starts(b"\0\0\x01\0") => "image/x-icon",
        _ if at(4, b"ftypavif") || at(4, b"ftypavis") => "image/avif",
        _ if at(4, b"ftyphei") || at(4, b"ftypmif1") => "image/heic",
        _ if at(4, b"ftypM4A") => "audio/mp4",
        _ if at(4, b"ftypqt") => "video/quicktime",
        _ if at(4, b"ftyp") => "video/mp4",
        _ if starts(b"\x1aE\xdf\xa3") => "video/webm",
        _ if starts(b"OggS") => "audio/ogg",
        _ if starts(b"fLaC") => "audio/flac",
        _ if starts(b"ID3") || starts(b"\xff\xfb") || starts(b"\xff\xf3") => "audio/mpeg",
        _ if starts(b"%PDF-") => "application/pdf",
        _ if starts(b"PK\x03\x04") => "application/zip",
        _ if starts(b"\x1f\x8b") => "application/gzip",
        _ => return markup(head),
    })
}

/// HTML and SVG, which have no fixed beginning but are the two a browser would run.
fn markup(head: &[u8]) -> Option<&'static str> {
    let text = String::from_utf8_lossy(head)
        .trim_start_matches('\u{feff}')
        .trim_start()
        .to_ascii_lowercase();
    if text.starts_with("<!doctype html")
        || ["<html", "<head", "<body", "<script", "<iframe"]
            .iter()
            .any(|t| text.starts_with(t))
    {
        return Some("text/html");
    }
    if (text.starts_with("<?xml") || text.starts_with("<!--") || text.starts_with("<!doctype svg"))
        && text.contains("<svg")
        || text.starts_with("<svg")
    {
        return Some("image/svg+xml");
    }
    None
}

/// The type a file is kept as, from what the sender said and what its first bytes are.
///
/// The bytes win, except where they are known to be ambiguous: an office document is a zip, and
/// some containers hold sound and film alike.
pub fn settle_type(declared: &str, head: &[u8]) -> String {
    let declared: String = declared
        .trim()
        .chars()
        .filter(|c| c.is_ascii_graphic() || *c == ' ')
        .take(127)
        .collect();
    let plain = declared
        .split(';')
        .next()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let well_formed = plain.split_once('/').is_some_and(|(a, b)| {
        !a.is_empty()
            && !b.is_empty()
            && !b.contains('/')
            && plain
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"/.+-_".contains(&c))
    });
    let said = if well_formed && plain != UNKNOWN_TYPE {
        Some(plain.as_str())
    } else {
        None
    };
    let kind = |t: &str| t.split('/').next().unwrap_or_default().to_owned();
    match (said, sniff(head)) {
        (None, found) => found.unwrap_or(UNKNOWN_TYPE).into(),
        // a document of an office program is a zip, HTML may be shown as the text it is, and
        // these containers hold sound or pictures alike
        (Some(said), Some("application/zip" | "application/gzip"))
            if kind(said) == "application" =>
        {
            declared
        }
        (Some(said), Some("text/html" | "image/svg+xml"))
            if said.starts_with("text/") || said.ends_with("xml") =>
        {
            declared
        }
        (
            Some(
                "audio/webm"
                | "audio/mp4"
                | "video/ogg"
                | "audio/x-wav"
                | "video/x-matroska"
                | "image/heif"
                | "audio/x-m4a"
                | "video/3gpp"
                | "image/vnd.microsoft.icon"
                | "application/ogg",
            ),
            Some(found),
        ) if matches!(kind(found).as_str(), "audio" | "video" | "image") => declared,
        (Some(said), Some(found)) if said == found => declared,
        (Some(_), Some(found)) => found.into(),
        // says it is a picture and does not begin like one
        (
            Some(
                "image/png" | "image/jpeg" | "image/gif" | "image/webp" | "image/avif"
                | "image/bmp" | "application/pdf" | "application/zip" | "video/mp4" | "video/webm",
            ),
            None,
        ) => UNKNOWN_TYPE.into(),
        (Some(_), None) => declared,
    }
}

#[cfg(test)]
mod tests {
    use super::settle_type;
    #[test]
    fn types() {
        let png = b"\x89PNG\r\n\x1a\nrest";
        for (declared, head, kept) in [
            ("image/png", &png[..], "image/png"),
            ("text/html", png, "image/png"),
            ("", png, "image/png"),
            ("image/png", b"hello", "application/octet-stream"),
            ("image/png", b"  <!DOCTYPE html><script>", "text/html"),
            ("image/jpeg", b"<svg onload=x>", "image/svg+xml"),
            ("", b"<?xml version='1.0'?><svg>", "image/svg+xml"),
            (
                "text/plain; charset=utf-8",
                b"hi",
                "text/plain; charset=utf-8",
            ),
            ("text/markdown", b"<html>", "text/markdown"),
            (
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                b"PK\x03\x04",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            ("image/png", b"PK\x03\x04", "application/zip"),
            ("nonsense", b"x", "application/octet-stream"),
            ("text/x\r\nset-cookie: a", b"x", "application/octet-stream"),
            ("", b"", "application/octet-stream"),
        ] {
            assert_eq!(settle_type(declared, head), kept, "{declared}");
        }
    }
}
