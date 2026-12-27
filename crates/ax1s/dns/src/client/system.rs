//! The servers this computer uses.

use super::{Dns, servers};
use crate::Result;
use ax1s_core::OrError;
use std::{
    net::{Ipv4Addr, SocketAddr},
    time::Duration,
};

const FILE: &str = "/etc/resolv.conf";
/// As many as the C library reads.
const MOST_SERVERS: usize = 3;

pub(super) fn read() -> Result<Dns> {
    let text = std::fs::read_to_string(FILE).or_unavailable(
        "This computer's DNS servers cannot be read from /etc/resolv.conf. Name them with Dns::new.",
    )?;
    Ok(from_text(&text))
}

fn from_text(text: &str) -> Dns {
    let mut found: Vec<SocketAddr> = Vec::new();
    let (mut timeout, mut attempts) = (None, None);
    for line in text.lines() {
        let line = line.split(['#', ';']).next().unwrap_or_default();
        let mut words = line.split_whitespace();
        match words.next() {
            Some("nameserver") if found.len() < MOST_SERVERS => {
                found.extend(words.next().and_then(server));
            }
            Some("options") => {
                for option in words {
                    match option.split_once(':') {
                        Some(("timeout", number)) => timeout = number.parse::<u64>().ok(),
                        Some(("attempts", number)) => attempts = number.parse::<u32>().ok(),
                        _ => {}
                    }
                }
            }
            _ => {}
        }
    }
    // Without any, it is the one on this computer (resolv.conf(5)).
    if found.is_empty() {
        found.push((Ipv4Addr::LOCALHOST, servers::PORT).into());
    }
    let mut dns = Dns::new(found);
    if let Some(seconds) = timeout {
        dns = dns.timeout(Duration::from_secs(seconds.clamp(1, 30)));
    }
    if let Some(attempts) = attempts {
        dns = dns.retries(attempts.clamp(1, 5) - 1);
    }
    dns
}

/// Also takes `fe80::1%2`, an address on one network card, when the card is a number.
fn server(text: &str) -> Option<SocketAddr> {
    servers::parse(text).or_else(|| format!("[{text}]:{}", servers::PORT).parse().ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_file_and_forgives_what_is_wrong_in_it() {
        let dns = from_text(
            "# ours\nsearch lan\nnameserver 10.0.0.1 # first\nnameserver nonsense\n\
             nameserver ::1\nnameserver fe80::1%2\nnameserver 9.9.9.9\n\
             options ndots:2 timeout:4 attempts:3\n",
        );
        let servers: Vec<String> = dns.servers().iter().map(ToString::to_string).collect();
        assert_eq!(servers, ["10.0.0.1:53", "[::1]:53", "[fe80::1%2]:53"]);
        assert_eq!((dns.timeout.as_secs(), dns.retries), (4, 2));
        assert_eq!(from_text("").servers()[0].to_string(), "127.0.0.1:53");
    }
}
