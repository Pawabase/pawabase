//! Just enough CBOR for passkeys.

/// A value. What passkeys do not use is not read.
#[derive(Debug, PartialEq)]
pub(super) enum Cbor<'a> {
    Int(i64),
    Bytes(&'a [u8]),
    Text(&'a str),
    List(Vec<Cbor<'a>>),
    Map(Vec<(Cbor<'a>, Cbor<'a>)>),
    Simple,
}

impl<'a> Cbor<'a> {
    /// Reads one value, and gives what comes after it.
    pub fn read(bytes: &'a [u8]) -> Option<(Self, &'a [u8])> {
        Self::deep(bytes, 0)
    }

    fn deep(bytes: &'a [u8], depth: u8) -> Option<(Self, &'a [u8])> {
        if depth > 8 {
            return None;
        }
        let (first, rest) = bytes.split_first()?;
        let (kind, small) = (first >> 5, first & 31);
        let (number, mut rest) = match small {
            0..=23 => (u64::from(small), rest),
            24..=27 => {
                let (number, rest) = rest.split_at_checked(1 << (small - 24))?;
                (number.iter().fold(0, |all, byte| all << 8 | u64::from(*byte)), rest)
            }
            _ => return None,
        };
        // A list cannot have more in it than there are bytes, so nothing is reserved for a lie.
        let count = usize::try_from(number).ok()?;
        let value = match kind {
            0 => Self::Int(number.try_into().ok()?),
            1 => Self::Int(-1 - i64::try_from(number).ok()?),
            2 | 3 => {
                let (bytes, after) = rest.split_at_checked(count)?;
                rest = after;
                match kind {
                    2 => Self::Bytes(bytes),
                    _ => Self::Text(std::str::from_utf8(bytes).ok()?),
                }
            }
            4 => {
                let mut list = Vec::new();
                for _ in 0..count {
                    let (value, after) = Self::deep(rest, depth + 1)?;
                    list.push(value);
                    rest = after;
                }
                Self::List(list)
            }
            5 => {
                let mut map = Vec::new();
                for _ in 0..count {
                    let (name, after) = Self::deep(rest, depth + 1)?;
                    let (value, after) = Self::deep(after, depth + 1)?;
                    map.push((name, value));
                    rest = after;
                }
                Self::Map(map)
            }
            7 => Self::Simple,
            _ => return None,
        };
        Some((value, rest))
    }

    pub fn get(&self, name: &Cbor<'_>) -> Option<&Cbor<'a>> {
        match self {
            Self::Map(map) => map.iter().find(|(key, _)| key == name).map(|(_, value)| value),
            _ => None,
        }
    }

    pub fn bytes(&self) -> Option<&'a [u8]> {
        match self {
            Self::Bytes(bytes) => Some(bytes),
            _ => None,
        }
    }

    pub fn int(&self) -> Option<i64> {
        match self {
            Self::Int(number) => Some(*number),
            _ => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_the_standard_shows() {
        let map = Cbor::read(&[0xa2, 0x01, 0x02, 0x03, 0x26, 9]).unwrap();
        assert_eq!(map.0.get(&Cbor::Int(3)), Some(&Cbor::Int(-7)));
        assert_eq!(map.1, [9]);
        assert_eq!(Cbor::read(&[0x19, 0x03, 0xe8]).unwrap().0, Cbor::Int(1000));
        assert_eq!(Cbor::read(b"\x64IETF").unwrap().0, Cbor::Text("IETF"));
    }

    #[test]
    fn lies_do_no_harm() {
        assert!(Cbor::read(&[]).is_none());
        assert!(Cbor::read(&[0x5b, 255, 255, 255, 255, 255, 255, 255, 255]).is_none());
        assert!(Cbor::read(&[0x9b, 0, 0, 0, 255, 255, 255, 255, 255, 1]).is_none());
        assert!(Cbor::read(&[0x81; 100_000]).is_none());
    }
}
