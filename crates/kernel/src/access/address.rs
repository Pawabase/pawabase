//! The address a request came from.

use std::net::IpAddr;

use axum::http::HeaderMap;

/// The address of whoever asked.
///
/// `peer` is who connected to us. With proxies of ours in front that is a proxy, and the address
/// is in `X-Forwarded-For`, to which every proxy adds the one it saw. Anyone can send that header
/// themselves, so only as many entries from the end are believed as there are proxies: what is
/// before them may be made up, for example to get around a limit.
pub fn address(headers: &HeaderMap, peer: Option<IpAddr>, proxies: usize) -> String {
    let given: Vec<&str> = headers
        .get_all("x-forwarded-for")
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
        .map(str::trim)
        .collect();
    let forwarded = given
        .len()
        .checked_sub(proxies)
        .and_then(|index| given.get(index))
        .or(given.first())
        .and_then(|value| value.parse::<IpAddr>().ok());
    if proxies > 0
        && let Some(ip) = forwarded
    {
        return ip.to_string();
    }
    peer.map(|ip| ip.to_canonical().to_string())
        .unwrap_or_default()
}
