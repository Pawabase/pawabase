//! The kinds of records.

use crate::Error;
use std::{fmt, str::FromStr};

/// A kind of record, such as [`Kind::Mx`].
///
/// ```
/// use ax1s_dns::Kind;
/// assert_eq!("aaaa".parse::<Kind>().unwrap(), Kind::Aaaa);
/// assert_eq!(Kind::from(65), Kind::Other(65));
/// assert_eq!(Kind::Other(65).to_string(), "TYPE65");
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum Kind {
    /// An IPv4 address.
    A,
    /// An IPv6 address.
    Aaaa,
    /// Another name for a name.
    Cname,
    /// A mail server.
    Mx,
    /// Text.
    Txt,
    /// A name server.
    Ns,
    /// How the zone is kept.
    Soa,
    /// Who may give out certificates.
    Caa,
    /// Where a service runs.
    Srv,
    /// The name of an address.
    Ptr,
    /// Any other kind, by its number. Its records are kept as bytes.
    Other(u16),
}

const NAMED: [(Kind, u16, &str); 10] = [
    (Kind::A, 1, "A"),
    (Kind::Ns, 2, "NS"),
    (Kind::Cname, 5, "CNAME"),
    (Kind::Soa, 6, "SOA"),
    (Kind::Ptr, 12, "PTR"),
    (Kind::Mx, 15, "MX"),
    (Kind::Txt, 16, "TXT"),
    (Kind::Aaaa, 28, "AAAA"),
    (Kind::Srv, 33, "SRV"),
    (Kind::Caa, 257, "CAA"),
];

impl Kind {
    /// Whatever there is. Most servers, this one too, answer it with only some of the records.
    pub const ANY: Kind = Kind::Other(255);
    /// The record that carries EDNS.
    pub(crate) const OPT: Kind = Kind::Other(41);

    /// Its number in messages.
    pub fn number(self) -> u16 {
        match self {
            Kind::Other(number) => number,
            named => NAMED
                .iter()
                .find(|(kind, ..)| *kind == named)
                .map_or(0, |(_, n, _)| *n),
        }
    }

    /// Kinds that ask for something other than records, such as a copy of the whole zone.
    pub(crate) fn is_transfer(self) -> bool {
        matches!(self.number(), 249..=254)
    }
}

impl From<u16> for Kind {
    fn from(number: u16) -> Self {
        NAMED
            .iter()
            .find(|(_, n, _)| *n == number)
            .map_or(Kind::Other(number), |(kind, ..)| *kind)
    }
}

impl fmt::Display for Kind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match NAMED.iter().find(|(_, n, _)| *n == self.number()) {
            Some((.., name)) => f.pad(name),
            None if *self == Kind::ANY => f.pad("ANY"),
            None => f.pad(&format!("TYPE{}", self.number())),
        }
    }
}

impl FromStr for Kind {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self, Error> {
        if let Some((kind, ..)) = NAMED
            .iter()
            .find(|(.., name)| name.eq_ignore_ascii_case(text))
        {
            return Ok(*kind);
        }
        let upper = text.to_ascii_uppercase();
        if upper == "ANY" {
            return Ok(Kind::ANY);
        }
        upper
            .strip_prefix("TYPE")
            .and_then(|number| number.parse::<u16>().ok())
            .map(Kind::from)
            .ok_or_else(|| Error::invalid(format!("{text:?} is not a kind of DNS record.")))
    }
}
