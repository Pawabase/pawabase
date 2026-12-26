//! Who is asking, also behind proxies.

use ax1s_http::{Request, RequestExt};
use std::net::{IpAddr, SocketAddr};

/// The address of who is asking, when `proxies` servers of yours stand in front of this one.
///
/// Every proxy adds the address it was called from to the end of `X-Forwarded-For`, so with one
/// proxy the last address is the right one, with two the one before it. Everything further left was
/// sent by the caller and may be a lie. With `0`, or when the header has too few addresses, it is
/// the address the connection comes from.
///
/// Give the right number: with too many, callers can choose their own address.
pub fn client_ip(req: &Request, proxies: usize) -> Option<IpAddr> {
    let forwarded = || {
        let headers = req.headers().get_all("x-forwarded-for").iter().rev();
        let addresses = headers.flat_map(|value| value.to_str().unwrap_or_default().rsplit(','));
        read(addresses.map(str::trim).nth(proxies.checked_sub(1)?)?)
    };
    forwarded().or_else(|| req.ip()).map(|ip| ip.to_canonical())
}

/// `1.2.3.4`, `1.2.3.4:80`, `::1` or `[::1]:80`.
fn read(text: &str) -> Option<IpAddr> {
    let bare = text
        .strip_prefix('[')
        .and_then(|text| text.strip_suffix(']'))
        .unwrap_or(text);
    bare.parse()
        .ok()
        .or_else(|| text.parse::<SocketAddr>().ok().map(|address| address.ip()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use ax1s_http::Body;

    fn ip(headers: &[&str], proxies: usize) -> Option<String> {
        let mut req = Request::new(Body::empty());
        for value in headers {
            req.headers_mut()
                .append("x-forwarded-for", value.parse().unwrap());
        }
        client_ip(&req, proxies).map(|ip| ip.to_string())
    }

    #[test]
    fn counts_from_the_right() {
        let list = ["6.6.6.6, 1.1.1.1", "2.2.2.2:99,[::3]:80"];
        assert_eq!(ip(&list, 1).unwrap(), "::3");
        assert_eq!(ip(&list, 2).unwrap(), "2.2.2.2");
        assert_eq!(ip(&list, 3).unwrap(), "1.1.1.1");
        assert_eq!(ip(&["::ffff:1.2.3.4"], 1).unwrap(), "1.2.3.4");
        for (list, proxies) in [(&list[..], 0), (&list, 9), (&["unknown"], 1), (&[""], 1)] {
            assert_eq!(ip(list, proxies), None);
        }
    }
}
