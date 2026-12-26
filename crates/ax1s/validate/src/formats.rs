//! Emails, addresses of pages, and other text with a form.

use std::net::Ipv6Addr;

/// `name@example.com`. Whether it exists, only sending a message can tell.
pub(crate) fn is_email(text: &str) -> bool {
    let Some((name, host)) = text.rsplit_once('@') else {
        return false;
    };
    let good = |c: char| c.is_alphanumeric() || "!#$%&'*+/=?^_`{|}~-".contains(c);
    text.len() <= 254
        && name.len() <= 64
        && name
            .split('.')
            .all(|part| !part.is_empty() && part.chars().all(good))
        && host.contains('.')
        && is_name(host)
}

/// `http://` or `https://`, a host, and maybe a port and the rest. No names and passwords.
pub(crate) fn is_url(text: &str) -> bool {
    let Some((scheme, rest)) = text.split_once("://") else {
        return false;
    };
    if !(scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https")) {
        return false;
    }
    if text
        .chars()
        .any(|c| c.is_whitespace() || c.is_control() || "\\<>\"".contains(c))
    {
        return false;
    }
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default();
    if let Some(inside) = host.strip_prefix('[') {
        let Some((ip, port)) = inside.split_once(']') else {
            return false;
        };
        return ip.parse::<Ipv6Addr>().is_ok()
            && (port.is_empty() || port.strip_prefix(':').is_some_and(is_port));
    }
    match host.split_once(':') {
        Some((host, port)) => is_host(host) && is_port(port),
        None => is_host(host),
    }
}

fn is_port(text: &str) -> bool {
    text.bytes().all(|b| b.is_ascii_digit()) && text.parse::<u16>().is_ok()
}

fn is_host(text: &str) -> bool {
    text.parse::<std::net::Ipv4Addr>().is_ok() || is_name(text)
}

/// The name of a host. The last part is never a number, or it would be a broken IP address.
fn is_name(text: &str) -> bool {
    let part = |part: &str| {
        (1..=63).contains(&part.len())
            && !part.starts_with('-')
            && !part.ends_with('-')
            && part.chars().all(|c| c.is_alphanumeric() || c == '-')
    };
    let last = text.rsplit('.').next().unwrap_or_default();
    text.len() <= 253 && text.split('.').all(part) && !last.bytes().all(|b| b.is_ascii_digit())
}

/// `67e55044-10b1-426f-9247-bb680e5fe0c8`.
pub(crate) fn is_uuid(text: &str) -> bool {
    text.len() == 36
        && text.bytes().enumerate().all(|(i, byte)| match i {
            8 | 13 | 18 | 23 => byte == b'-',
            _ => byte.is_ascii_hexdigit(),
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn emails() {
        for good in [
            "ada@example.com",
            "a.b+c@mail.example.co",
            "o'neil@x.io",
            "jörg@müller.de",
        ] {
            assert!(is_email(good), "{good}");
        }
        let long = format!("{}@example.com", "a".repeat(65));
        for bad in [
            "",
            "ada",
            "@example.com",
            "ada@",
            "ada@localhost",
            "a b@example.com",
            "a@b@example.com",
            ".ada@example.com",
            "a..b@example.com",
            "ada@-x.com",
            "ada@x..com",
            "ada@example.com.",
            "ada@1.2.3.4",
            "ada@example.com\n",
            "a\r\nBcc:x@example.com",
            &long,
        ] {
            assert!(!is_email(bad), "{bad}");
        }
    }

    #[test]
    fn urls() {
        for good in [
            "https://example.com",
            "HTTP://localhost:3000/a?b=c#d",
            "http://10.0.0.1/",
            "http://[::1]:80/x",
            "https://bücher.de/ä",
        ] {
            assert!(is_url(good), "{good}");
        }
        for bad in [
            "",
            "example.com",
            "ftp://example.com",
            "javascript://example.com/%0aalert(1)",
            "https://",
            "https:///x",
            "https://a b.com",
            "https://x.com:99999",
            "https://x.com:",
            "https://x.com:+80",
            "https://good.com@evil.com",
            "http://999.1.1.1",
            "http://[::1",
            "http://[x]",
            "https://x.com\\@y",
        ] {
            assert!(!is_url(bad), "{bad}");
        }
    }

    #[test]
    fn uuids() {
        assert!(is_uuid("67e55044-10b1-426f-9247-bb680e5fe0c8"));
        assert!(!is_uuid("67e55044-10b1-426f-9247-bb680e5fe0cg"));
        assert!(!is_uuid("67e5504410b1426f9247bb680e5fe0c8"));
    }
}
