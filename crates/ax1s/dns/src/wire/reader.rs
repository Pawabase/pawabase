//! Reads messages. It takes any bytes: they are strangers'.

use super::{Broken, HEADER};
use crate::name::{LONGEST_NAME, push_label};

/// Goes through the bytes of one message.
#[derive(Clone)]
pub(crate) struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    pub fn new(bytes: &'a [u8]) -> Self {
        Self { bytes, at: 0 }
    }

    /// Where it is, counted from the start of the message.
    pub fn at(&self) -> usize {
        self.at
    }

    pub fn is_done(&self) -> bool {
        self.at >= self.bytes.len()
    }

    pub fn take(&mut self, count: usize) -> Result<&'a [u8], Broken> {
        let end = self.at.checked_add(count).ok_or(Broken)?;
        let taken = self.bytes.get(self.at..end).ok_or(Broken)?;
        self.at = end;
        Ok(taken)
    }

    /// Everything that is left.
    pub fn rest(&mut self) -> &'a [u8] {
        let rest = self.bytes.get(self.at..).unwrap_or_default();
        self.at = self.bytes.len();
        rest
    }

    pub fn array<const N: usize>(&mut self) -> Result<[u8; N], Broken> {
        self.take(N)?.try_into().map_err(|_| Broken)
    }

    pub fn u8(&mut self) -> Result<u8, Broken> {
        self.array::<1>().map(|[byte]| byte)
    }

    pub fn u16(&mut self) -> Result<u16, Broken> {
        self.array().map(u16::from_be_bytes)
    }

    pub fn u32(&mut self) -> Result<u32, Broken> {
        self.array().map(u32::from_be_bytes)
    }

    /// A length in one byte, and that many bytes.
    pub fn short(&mut self) -> Result<&'a [u8], Broken> {
        let length = self.u8()?;
        self.take(usize::from(length))
    }

    /// The next `count` bytes on their own. Names in them may still point back into the message.
    pub fn part(&mut self, count: usize) -> Result<Reader<'a>, Broken> {
        let start = self.at;
        self.take(count)?;
        Ok(Reader {
            bytes: &self.bytes[..self.at],
            at: start,
        })
    }

    /// A name, also one that goes on elsewhere in the message.
    ///
    /// Each pointer must go further back than the one before, so this always ends.
    pub fn name(&mut self) -> Result<String, Broken> {
        let mut name = String::new();
        let mut size = 1;
        let mut place = self.clone();
        let mut earliest = self.at;
        let mut jumped = false;
        loop {
            let length = place.u8()?;
            match length >> 6 {
                0 if length == 0 => break,
                0 => {
                    let label = place.take(usize::from(length))?;
                    size += 1 + label.len();
                    if size > LONGEST_NAME {
                        return Err(Broken);
                    }
                    push_label(&mut name, label);
                }
                3 => {
                    let low = place.u8()?;
                    let target = usize::from(u16::from_be_bytes([length & 0x3f, low]));
                    if !jumped {
                        self.at = place.at;
                        jumped = true;
                    }
                    if target >= earliest || target < HEADER {
                        return Err(Broken);
                    }
                    earliest = target;
                    place.at = target;
                }
                _ => return Err(Broken),
            }
        }
        if !jumped {
            self.at = place.at;
        }
        Ok(if name.is_empty() { ".".into() } else { name })
    }
}
