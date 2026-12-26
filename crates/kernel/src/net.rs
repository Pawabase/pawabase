//! Asking addresses other people gave us, without being sent into our own network.
//!
//! A webhook or a function may name any address. Without this, someone could name one that only we
//! can reach, such as the database's or the cloud's own (169.254.169.254), and read the answer.
//!
//! It takes both [`check`] and [`public_client`]: the first refuses an address written as a
//! number, the second a name that leads to one. The name is judged at the moment of connecting,
//! so it cannot be changed in between.

use std::{
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr},
    sync::Arc,
    time::Duration,
};

use reqwest::{
    Client, Url,
    dns::{Addrs, Name, Resolve, Resolving},
    redirect::Policy,
};

use crate::{Error, Result};

/// Whether an address is on the open internet.
pub fn is_public(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(ip) => is_public_v4(ip),
        IpAddr::V6(ip) => is_public_v6(ip),
    }
}

fn is_public_v4(ip: Ipv4Addr) -> bool {
    let [a, b, c, _] = ip.octets();
    let reserved = ip.is_private()
        || ip.is_loopback()
        || ip.is_link_local()
        || ip.is_broadcast()
        || ip.is_documentation()
        || ip.is_unspecified()
        || ip.is_multicast()
        // "this network", and what is kept for later
        || a == 0
        || a >= 240
        // shared between a provider and its customers
        || (a == 100 && (64..128).contains(&b))
        // for protocols, and for measuring networks
        || (a == 192 && b == 0 && c == 0)
        || (a == 198 && (b == 18 || b == 19));
    !reserved
}

fn is_public_v6(ip: Ipv6Addr) -> bool {
    let words = ip.segments();
    // An IPv4 address inside an IPv6 one (6to4, NAT64) is judged as what it is.
    if words[0] == 0x2002 {
        return is_public_v4(v4_inside(words[1], words[2]));
    }
    if words[..6] == [0x64, 0xff9b, 0, 0, 0, 0] {
        return is_public_v4(v4_inside(words[6], words[7]));
    }
    let reserved = ip == Ipv6Addr::LOCALHOST
        || ip.is_unspecified()
        || ip.is_multicast()
        // private networks, and one link only
        || (words[0] & 0xfe00) == 0xfc00
        || (words[0] & 0xffc0) == 0xfe80
        // for documentation, and for nowhere
        || (words[0] == 0x2001 && words[1] == 0xdb8)
        || words[0] == 0x100;
    !reserved
}

fn v4_inside(high: u16, low: u16) -> Ipv4Addr {
    let ([a, b], [c, d]) = (high.to_be_bytes(), low.to_be_bytes());
    Ipv4Addr::new(a, b, c, d)
}

/// Looks names up and keeps only addresses on the open internet.
struct Public;

impl Resolve for Public {
    fn resolve(&self, name: Name) -> Resolving {
        Box::pin(async move {
            let found: Vec<SocketAddr> = tokio::net::lookup_host((name.as_str(), 0))
                .await?
                .filter(|address| is_public(address.ip()))
                .collect();
            if found.is_empty() {
                return Err("this address is not on the open internet".into());
            }
            Ok(Box::new(found.into_iter()) as Addrs)
        })
    }
}

/// Whether an address may be asked at all: http(s), and not a private address written as a number.
///
/// `private` allows those too, for development.
pub fn check(url: &str, private: bool) -> Result<Url> {
    let bad = |message: &str| Error::invalid(message).code("invalid_url");
    let parsed = Url::parse(url).map_err(|_| bad("That is not a web address."))?;
    if !matches!(parsed.scheme(), "https" | "http") {
        return Err(bad("The address must start with https:// or http://."));
    }
    if private {
        return Ok(parsed);
    }
    let host = parsed
        .host_str()
        .unwrap_or_default()
        .trim_matches(['[', ']']);
    if host.is_empty()
        || host.eq_ignore_ascii_case("localhost")
        || host.parse::<IpAddr>().is_ok_and(|ip| !is_public(ip))
    {
        return Err(bad("The address must be on the open internet."));
    }
    Ok(parsed)
}

/// A client that only connects to the open internet and follows no redirects, which could lead
/// anywhere. Call [`check`] on the address first. `private` allows this machine too, for
/// development.
pub fn public_client(private: bool, timeout: Duration) -> Client {
    let builder = Client::builder()
        .use_rustls_tls()
        .timeout(timeout)
        .connect_timeout(Duration::from_secs(5))
        .redirect(Policy::none())
        .no_proxy()
        .user_agent("Pawabase/1");
    let builder = if private {
        builder
    } else {
        builder.dns_resolver(Arc::new(Public))
    };
    builder.build().expect("a client")
}

/// Whether an address is one of these, or in one of these ranges (`10.0.0.0/8`). What cannot be
/// read, in `ip` or in the list, matches nothing.
pub fn among(ip: &str, all: &[String]) -> bool {
    let Ok(ip) = ip.parse::<IpAddr>() else {
        return false;
    };
    let (mine, bits) = as_number(ip);
    all.iter().any(|one| {
        let one = one.trim();
        let (base, size) = match one.split_once('/') {
            Some((base, size)) => (base, Some(size)),
            None => (one, None),
        };
        let Ok(base) = base.parse::<IpAddr>() else {
            return false;
        };
        let (base, base_bits) = as_number(base);
        let Ok(size) = size.map_or(Ok(base_bits), str::parse::<u32>) else {
            return false;
        };
        // `size == 0` by itself: moving a number by all of its bits is an error.
        base_bits == bits
            && size <= base_bits
            && (size == 0 || (mine ^ base) >> (base_bits - size) == 0)
    })
}

/// An address as a number, and how many bits it has.
fn as_number(ip: IpAddr) -> (u128, u32) {
    match ip.to_canonical() {
        IpAddr::V4(ip) => (u128::from(u32::from(ip)), 32),
        IpAddr::V6(ip) => (u128::from(ip), 128),
    }
}
