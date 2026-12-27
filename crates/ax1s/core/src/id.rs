//! Ids that sort by the time they were made. The layout is that of a ULID.

use serde::{Deserialize, Deserializer, Serialize, Serializer, de};
use std::{
    fmt,
    str::FromStr,
    sync::Mutex,
    time::{SystemTime, UNIX_EPOCH},
};

const LETTERS: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const RANDOM_BITS: u32 = 80;

/// 48 bits of time and 80 of chance, written in 26 letters and digits.
///
/// Later ids are always greater, also within one millisecond of one process.
/// **An id is not a secret**: do not use it as a password or a token.
///
/// ```
/// use ax1s_core::Id;
/// let (first, second) = (Id::new(), Id::new());
/// assert!(first < second);
/// assert_eq!(first.to_string().parse::<Id>().unwrap(), first);
/// ```
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Id(u128);

/// The text is not an [`Id`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct IdError;

impl fmt::Display for IdError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("This is not an id.")
    }
}

impl std::error::Error for IdError {}

impl Id {
    /// A new id, greater than every one this process made before.
    #[allow(clippy::new_without_default)]
    pub fn new() -> Self {
        static LAST: Mutex<u128> = Mutex::new(0);
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis();
        let fresh = (now << RANDOM_BITS) | (fastrand::u128(..) >> 48);
        let mut last = LAST.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        // In the same millisecond, or when the clock went back, go on from the last one.
        *last = if fresh >> RANDOM_BITS > *last >> RANDOM_BITS { fresh } else { *last + 1 };
        Self(*last)
    }

    /// When it was made, in milliseconds since 1970.
    pub fn millis(self) -> u64 {
        (self.0 >> RANDOM_BITS) as u64
    }

    /// The id as a number.
    pub fn to_u128(self) -> u128 {
        self.0
    }

    /// The id of a number.
    pub fn from_u128(number: u128) -> Self {
        Self(number)
    }
}

impl fmt::Display for Id {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut text = [0u8; 26];
        for (i, letter) in text.iter_mut().enumerate() {
            *letter = LETTERS[(self.0 >> (125 - i * 5)) as usize & 31];
        }
        f.pad(std::str::from_utf8(&text).map_err(|_| fmt::Error)?)
    }
}

impl fmt::Debug for Id {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Id({self})")
    }
}

impl FromStr for Id {
    type Err = IdError;

    fn from_str(text: &str) -> Result<Self, IdError> {
        let bytes = text.as_bytes();
        // 26 letters hold 130 bits, so the first one can only be 0 to 7.
        if bytes.len() != 26 || !(b'0'..=b'7').contains(&bytes[0]) {
            return Err(IdError);
        }
        bytes
            .iter()
            .try_fold(0u128, |id, byte| {
                let value = LETTERS.iter().position(|l| *l == byte.to_ascii_uppercase())?;
                Some((id << 5) | value as u128)
            })
            .map(Self)
            .ok_or(IdError)
    }
}

impl Serialize for Id {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

impl<'de> Deserialize<'de> for Id {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        std::borrow::Cow::<str>::deserialize(deserializer)?.parse().map_err(de::Error::custom)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_always_go_up_and_survive_being_written() {
        let ids: Vec<Id> = (0..10_000).map(|_| Id::new()).collect();
        assert!(ids.windows(2).all(|pair| pair[0] < pair[1]));
        assert!(ids.windows(2).all(|pair| pair[0].to_string() < pair[1].to_string()));
        assert_eq!(ids[7].to_string().parse(), Ok(ids[7]));
        assert_eq!("8ZZZZZZZZZZZZZZZZZZZZZZZZZ".parse::<Id>(), Err(IdError));
    }
}
