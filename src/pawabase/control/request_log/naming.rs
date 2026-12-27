//! Names for things that come in endless forms: routes, programs, parts.
//!
//! Counting by path would give every order a row of its own. These functions give all calls of a
//! kind the same name.

use std::sync::LazyLock;

use regex::Regex;

/// Deeper addresses are cut here.
const MOST_PARTS: usize = 7;
const LONGEST_PART: usize = 60;

/// Every name that [`known_as`] gives.
pub const PARTS: [&str; 7] =
    ["tablo", "idhub", "storage_api", "functions", "realtime", "mail", "control"];

/// What Studio calls each part. The names are those of the services Pawabase had before it was one
/// program, and Studio still asks by them.
pub fn known_as(service: &str) -> &'static str {
    match service {
        "data" => "tablo",
        "auth" => "idhub",
        "files" => "storage_api",
        "functions" => "functions",
        "realtime" => "realtime",
        "mail" => "mail",
        _ => "control",
    }
}

/// One name for every call of a kind: `/rest/v1/orders/42` is `/rest/v1/orders/:id`.
pub fn route_of(path: &str) -> String {
    let parts: Vec<String> = path
        .split('/')
        .map(|part| {
            if is_id(part) {
                ":id".into()
            } else if is_file(part) {
                ":file".into()
            } else {
                part.chars().take(LONGEST_PART).collect()
            }
        })
        .collect();
    if parts.len() > MOST_PARTS {
        format!("{}/…", parts[..MOST_PARTS].join("/"))
    } else {
        parts.join("/")
    }
}

/// A number, a UUID, a long hexadecimal word, or a long word with a digit in it.
fn is_id(part: &str) -> bool {
    let bytes = part.as_bytes();
    let number = !bytes.is_empty() && bytes.iter().all(u8::is_ascii_digit);
    let hexadecimal = bytes.len() >= 12 && bytes.iter().all(u8::is_ascii_hexdigit);
    let uuid =
        bytes.len() == 36 && bytes.iter().all(|byte| byte.is_ascii_hexdigit() || *byte == b'-');
    let made_up = bytes.len() >= 16
        && bytes.iter().any(u8::is_ascii_digit)
        && bytes.iter().all(|byte| byte.is_ascii_alphanumeric() || b"_-".contains(byte));
    number || hexadecimal || uuid || made_up
}

/// Something with a short ending: `photo.jpg`.
fn is_file(part: &str) -> bool {
    part.rsplit_once('.').is_some_and(|(name, ending)| {
        !name.is_empty()
            && (1..=5).contains(&ending.len())
            && ending.bytes().all(|byte| byte.is_ascii_alphanumeric())
    })
}

/// What kind of program asked, going by its `User-Agent`. The first that fits.
///
/// The order matters: Edge also says it is Chrome, and Chrome also says it is Safari.
pub fn agent_of(agent: Option<&str>) -> &'static str {
    static KINDS: LazyLock<Vec<(&str, Regex)>> = LazyLock::new(|| {
        [
            (
                "bot",
                "(?i)bot|crawl|spider|slurp|facebookexternalhit|scanner|nmap|sqlmap|nikto|zgrab|masscan",
            ),
            ("pawabase sdk", "(?i)pawabase"),
            ("curl", "(?i)^curl|^wget"),
            ("python", "(?i)python|httpx|aiohttp"),
            ("node", "(?i)node|undici|axios|got "),
            ("go", "(?i)^go-http"),
            ("mobile app", "(?i)okhttp|dart|cfnetwork|expo"),
            ("postman", "(?i)postman|insomnia"),
            ("edge", "Edg/"),
            ("firefox", "Firefox/"),
            ("chrome", "Chrome/|CriOS/"),
            ("safari", "Safari/"),
        ]
        .into_iter()
        .filter_map(|(name, pattern)| Some((name, Regex::new(pattern).ok()?)))
        .collect()
    });
    let Some(agent) = agent else {
        return "none";
    };
    KINDS.iter().find(|(_, pattern)| pattern.is_match(agent)).map_or("other", |(name, _)| name)
}
