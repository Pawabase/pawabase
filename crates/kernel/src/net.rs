//! Asking addresses other people gave us, without being sent into our own network.

use std::{net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr}, sync::Arc, time::Duration};
use reqwest::dns::{Addrs, Name, Resolve, Resolving};

/// Whether an address is on the open internet.
pub fn is_public(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(v4) => {
            let [a, b, c, _] = v4.octets();
            !(v4.is_private() || v4.is_loopback() || v4.is_link_local() || v4.is_broadcast() || v4.is_documentation() || v4.is_unspecified() || v4.is_multicast()
                || a == 0 || a >= 240 || (a == 100 && (64..128).contains(&b)) || (a == 192 && b == 0 && c == 0) || (a == 198 && (b == 18 || b == 19)))
        }
        IpAddr::V6(v6) => {
            let s = v6.segments();
            // an IPv4 address inside an IPv6 one (6to4, NAT64) is judged as what it is
            if s[0] == 0x2002 { return is_public(Ipv4Addr::new((s[1] >> 8) as u8, s[1] as u8, (s[2] >> 8) as u8, s[2] as u8).into()); }
            if s[..6] == [0x64, 0xff9b, 0, 0, 0, 0] { return is_public(Ipv4Addr::new((s[6] >> 8) as u8, s[6] as u8, (s[7] >> 8) as u8, s[7] as u8).into()); }
            !(v6 == Ipv6Addr::LOCALHOST || v6.is_unspecified() || v6.is_multicast() || (s[0] & 0xfe00) == 0xfc00 || (s[0] & 0xffc0) == 0xfe80 || (s[0] == 0x2001 && s[1] == 0xdb8) || s[0] == 0x100)
        }
    }
}
struct Public;
impl Resolve for Public {
    fn resolve(&self, name: Name) -> Resolving {
        Box::pin(async move {
            let found: Vec<SocketAddr> = tokio::net::lookup_host((name.as_str(), 0)).await?.filter(|a| is_public(a.ip())).collect();
            if found.is_empty() { return Err("this address is not on the open internet".into()); }
            Ok(Box::new(found.into_iter()) as Addrs)
        })
    }
}
/// Whether an address may be asked at all: http(s), and not a private address written as a number.
pub fn check(url: &str, private: bool) -> crate::Result<reqwest::Url> {
    let bad = |m: &str| crate::Error::invalid(m).code("invalid_url");
    let parsed = reqwest::Url::parse(url).map_err(|_| bad("That is not a web address."))?;
    if !matches!(parsed.scheme(), "https" | "http") { return Err(bad("The address must start with https:// or http://.")); }
    if private { return Ok(parsed); }
    let host = parsed.host_str().unwrap_or_default().trim_matches(['[', ']']);
    if host.is_empty() || host.eq_ignore_ascii_case("localhost") || host.parse::<IpAddr>().is_ok_and(|ip| !is_public(ip)) { return Err(bad("The address must be on the open internet.")); }
    Ok(parsed)
}
/// A client that only connects to the open internet and follows no redirects. Call [`check`] on the address first. `private` allows this machine too, for development.
pub fn public_client(private: bool, timeout: Duration) -> reqwest::Client {
    let builder = reqwest::Client::builder().use_rustls_tls().timeout(timeout).connect_timeout(Duration::from_secs(5)).redirect(reqwest::redirect::Policy::none()).no_proxy().user_agent("Pawabase/1");
    if private { builder } else { builder.dns_resolver(Arc::new(Public)) }.build().expect("a client")
}
/// Whether an address is one of these, or in one of these ranges (`10.0.0.0/8`).
pub fn among(ip: &str, all: &[String]) -> bool {
    let Ok(ip) = ip.parse::<IpAddr>() else { return false };
    let number = |ip: IpAddr| match ip.to_canonical() { IpAddr::V4(v4) => (u128::from(u32::from(v4)), 32u32), IpAddr::V6(v6) => (u128::from(v6), 128) };
    let (mine, bits) = number(ip);
    all.iter().any(|one| {
        let (base, size) = one.trim().split_once('/').map_or((one.trim(), None), |(b, s)| (b, Some(s)));
        let Ok(base) = base.parse::<IpAddr>() else { return false };
        let (base, of) = number(base);
        let Ok(size) = size.map_or(Ok(of), str::parse::<u32>) else { return false };
        of == bits && size <= of && (size == 0 || (mine ^ base) >> (of - size) == 0)
    })
}
