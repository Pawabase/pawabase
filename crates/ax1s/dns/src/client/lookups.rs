//! One method for each kind of record.

use super::Dns;
use crate::{Caa, Data, Kind, Mx, Record, Result, Soa, Srv, name};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

/// Takes what is inside records of one kind.
macro_rules! only {
    ($records:expr, $kind:ident) => {
        $records
            .into_iter()
            .filter_map(|record: Record| match record.data {
                Data::$kind(inside) => Some(inside),
                _ => None,
            })
            .collect::<Vec<_>>()
    };
}

impl Dns {
    /// All addresses, IPv4 before IPv6.
    ///
    /// Both are asked for at once. When only one of the two fails, you get the other. An address
    /// gives itself, and `localhost` is this computer.
    pub async fn ip(&self, name: &str) -> Result<Vec<IpAddr>> {
        if let Ok(ip) = name.parse() {
            return Ok(vec![ip]);
        }
        let (v4, v6) = tokio::join!(self.ipv4(name), self.ipv6(name));
        let (v4, v6) = match (v4, v6) {
            (Ok(v4), Ok(v6)) => (v4, v6),
            (Ok(v4), Err(_)) if !v4.is_empty() => (v4, Vec::new()),
            (Err(_), Ok(v6)) if !v6.is_empty() => (Vec::new(), v6),
            (Err(error), _) | (_, Err(error)) => return Err(error),
        };
        Ok(v4
            .into_iter()
            .map(IpAddr::V4)
            .chain(v6.into_iter().map(IpAddr::V6))
            .collect())
    }

    /// The IPv4 addresses.
    pub async fn ipv4(&self, name: &str) -> Result<Vec<Ipv4Addr>> {
        if is_localhost(name)? {
            return Ok(vec![Ipv4Addr::LOCALHOST]);
        }
        Ok(only!(self.lookup(name, Kind::A).await?, A))
    }

    /// The IPv6 addresses.
    pub async fn ipv6(&self, name: &str) -> Result<Vec<Ipv6Addr>> {
        if is_localhost(name)? {
            return Ok(vec![Ipv6Addr::LOCALHOST]);
        }
        Ok(only!(self.lookup(name, Kind::Aaaa).await?, Aaaa))
    }

    /// The mail servers, the first choice first. Equal ones come in any order, to spread the mail.
    ///
    /// A single one called `"."` means: this domain takes no mail.
    pub async fn mx(&self, name: &str) -> Result<Vec<Mx>> {
        let mut servers = only!(self.lookup(name, Kind::Mx).await?, Mx);
        fastrand::shuffle(&mut servers);
        servers.sort_by_key(|server| server.priority);
        Ok(servers)
    }

    /// The texts, such as SPF rules and proofs of who owns a domain.
    pub async fn txt(&self, name: &str) -> Result<Vec<String>> {
        Ok(only!(self.lookup(name, Kind::Txt).await?, Txt))
    }

    /// Whether the name has exactly this text. Use it to check that someone owns a domain.
    ///
    /// It asks the server each time, because people try again right after they add the text. The
    /// server itself may still remember for a while that there was none.
    ///
    /// ```no_run
    /// # async fn example(dns: ax1s_dns::Dns, token: String) -> ax1s_dns::Result {
    /// if dns.has_txt("_verify.example.com", &token).await? {
    ///     println!("It is theirs.");
    /// }
    /// # Ok(()) }
    /// ```
    pub async fn has_txt(&self, name: &str, value: &str) -> Result<bool> {
        let records = self.fresh(name::clean(name)?, Kind::Txt).await?;
        Ok(only!(records, Txt).iter().any(|text| text == value))
    }

    /// The name this one is an alias for, if it is one. Only the next step, not the end.
    pub async fn cname(&self, name: &str) -> Result<Option<String>> {
        Ok(only!(self.lookup(name, Kind::Cname).await?, Cname).pop())
    }

    /// The name servers of a zone.
    pub async fn ns(&self, name: &str) -> Result<Vec<String>> {
        Ok(only!(self.lookup(name, Kind::Ns).await?, Ns))
    }

    /// Who may give out certificates for exactly this name.
    ///
    /// When it is empty, the rules of the name above it count: ask for that one next.
    pub async fn caa(&self, name: &str) -> Result<Vec<Caa>> {
        Ok(only!(self.lookup(name, Kind::Caa).await?, Caa))
    }

    /// Where a service runs, in the order to try them. Among equal priorities the order is by
    /// chance, and a larger weight comes first more often.
    pub async fn srv(&self, name: &str) -> Result<Vec<Srv>> {
        Ok(by_weight(only!(self.lookup(name, Kind::Srv).await?, Srv)))
    }

    /// How the zone of this name is kept, if the name is the top of a zone.
    pub async fn soa(&self, name: &str) -> Result<Option<Soa>> {
        Ok(only!(self.lookup(name, Kind::Soa).await?, Soa).pop())
    }

    /// The names of an address. Whoever holds the address chooses them, so look them up again with
    /// [`Dns::ip`] before you believe them.
    pub async fn ptr(&self, ip: IpAddr) -> Result<Vec<String>> {
        Ok(only!(
            self.lookup(&name::reverse_name(ip), Kind::Ptr).await?,
            Ptr
        ))
    }
}

/// `localhost` and what is below it never leave this computer (RFC 6761).
fn is_localhost(name: &str) -> Result<bool> {
    Ok(name::is_within(&name::clean(name)?, "localhost"))
}

/// The order of RFC 2782.
fn by_weight(mut left: Vec<Srv>) -> Vec<Srv> {
    left.sort_by_key(|srv| (srv.priority, srv.weight));
    let mut ordered = Vec::with_capacity(left.len());
    while let Some(priority) = left.first().map(|srv| srv.priority) {
        let same = left.iter().take_while(|srv| srv.priority == priority);
        let total: u32 = same.clone().map(|srv| u32::from(srv.weight)).sum();
        let pick = fastrand::u32(0..=total);
        let mut sum = 0;
        let at = same.map(|srv| u32::from(srv.weight)).position(|weight| {
            sum += weight;
            sum >= pick
        });
        ordered.push(left.remove(at.unwrap_or(0)));
    }
    ordered
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn heavier_services_come_first_more_often() {
        let srv = |priority, weight| Srv {
            priority,
            weight,
            port: 1,
            target: "a".into(),
        };
        let mut heavy_first = 0;
        for _ in 0..1000 {
            let order = by_weight(vec![srv(2, 9), srv(1, 10), srv(1, 90), srv(0, 0)]);
            let priorities: Vec<u16> = order.iter().map(|srv| srv.priority).collect();
            assert_eq!(priorities, [0, 1, 1, 2]);
            heavy_first += usize::from(order[1].weight == 90);
        }
        assert!((800..980).contains(&heavy_first), "{heavy_first}");
    }
}
