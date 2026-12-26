//! Reads `Accept-Encoding`.

use ax1s_http::{HeaderMap, header};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Encoding {
    Brotli,
    Gzip,
}

/// What the caller likes best of what we have. Brotli when it likes both the same.
pub(super) fn best(headers: &HeaderMap, brotli: bool, gzip: bool) -> Option<Encoding> {
    let (mut br, mut gz, mut plain, mut others) = (None, None, None, None);
    let values = headers.get_all(header::ACCEPT_ENCODING).iter();
    for one in values
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
    {
        let mut parts = one.split(';').map(str::trim);
        let name = parts.next().unwrap_or_default().to_ascii_lowercase();
        let quality = parts.find_map(|part| part.strip_prefix("q=").or(part.strip_prefix("Q=")));
        let quality = quality.map_or(1.0, |q| q.parse::<f32>().unwrap_or(0.0));
        let place = match name.as_str() {
            "br" => &mut br,
            "gzip" | "x-gzip" => &mut gz,
            "identity" => &mut plain,
            "*" => &mut others,
            _ => continue,
        };
        *place = Some(quality);
    }
    let br = br.or(others).filter(|q| brotli && *q > 0.0).unwrap_or(0.0);
    let gz = gz.or(others).filter(|q| gzip && *q > 0.0).unwrap_or(0.0);
    let (encoding, quality) = if br >= gz {
        (Encoding::Brotli, br)
    } else {
        (Encoding::Gzip, gz)
    };
    (quality > 0.0 && quality >= plain.unwrap_or(0.0)).then_some(encoding)
}

#[cfg(test)]
mod tests {
    use super::{Encoding::*, *};

    #[test]
    fn picks_what_the_caller_likes_best() {
        for (accept, wanted) in [
            ("gzip, deflate, br", Some(Brotli)),
            ("gzip", Some(Gzip)),
            ("br;q=0.5, gzip;q=0.8", Some(Gzip)),
            ("br; q=0, *", Some(Gzip)),
            ("GZIP;Q=0.1", Some(Gzip)),
            ("*;q=0", None),
            ("gzip;q=0", None),
            ("gzip;q=nan", None),
            ("identity, gzip;q=0.5", None),
            ("zstd", None),
            ("", None),
        ] {
            let mut headers = HeaderMap::new();
            headers.insert(header::ACCEPT_ENCODING, accept.parse().unwrap());
            assert_eq!(best(&headers, true, true), wanted, "{accept}");
        }
        assert_eq!(best(&HeaderMap::new(), true, true), None);
    }
}
