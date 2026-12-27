//! What goes over a WebSocket (RFC 6455).

use ax1s_core::Result;
use bytes::{Buf, BufMut, Bytes, BytesMut};
use serde::de::DeserializeOwned;
use std::fmt;

/// Text or bytes, as they came over a socket or are to go.
#[derive(Clone, PartialEq, Eq)]
pub struct Frame {
    pub(super) text: bool,
    pub(super) data: Bytes,
}

impl Frame {
    /// The text, unless it is bytes.
    pub fn text(&self) -> Option<&str> {
        self.text.then(|| std::str::from_utf8(&self.data).ok()).flatten()
    }

    /// The bytes, of text too.
    pub fn bytes(&self) -> &Bytes {
        &self.data
    }

    /// What it says, in JSON.
    pub fn json<T: DeserializeOwned>(&self) -> Result<T> {
        serde_json::from_slice(&self.data).map_err(|error| {
            let text = format!("The JSON is not right: {error}.");
            ax1s_core::Error::invalid(text).code("invalid_json")
        })
    }
}

impl fmt::Debug for Frame {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.text() {
            Some(text) => write!(f, "{text:?}"),
            None => write!(f, "{} bytes", self.data.len()),
        }
    }
}

macro_rules! frames {
    ($($type:ty: $text:literal;)*) => {$(
        impl From<$type> for Frame {
            fn from(data: $type) -> Self {
                Self { text: $text, data: data.into() }
            }
        }
    )*};
}

frames! {
    &'static str: true;
    String: true;
    Bytes: false;
    Vec<u8>: false;
}

pub(super) const TEXT: u8 = 1;
pub(super) const BINARY: u8 = 2;
pub(super) const CLOSE: u8 = 8;
pub(super) const PING: u8 = 9;
pub(super) const PONG: u8 = 10;

/// Why a connection ends, as the other side is told.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(super) struct Why(pub u16, pub &'static str);

/// Writes a frame of the server. Those are not masked, so it is the same for everyone.
pub(super) fn write(out: &mut BytesMut, kind: u8, data: &[u8]) {
    out.reserve(data.len() + 10);
    out.put_u8(0x80 | kind);
    match data.len() {
        size @ 0..=125 => out.put_u8(size as u8),
        size @ 126..=0xffff => {
            out.put_u8(126);
            out.put_u16(size as u16);
        }
        size => {
            out.put_u8(127);
            out.put_u64(size as u64);
        }
    }
    out.put_slice(data);
}

/// Puts frames together that came in pieces.
#[derive(Default)]
pub(super) struct Reader {
    whole: Option<(u8, BytesMut)>,
}

/// What came in.
#[derive(Debug, PartialEq)]
pub(super) enum Came {
    Frame(Frame),
    Ping(Bytes),
    Pong,
    /// The other side ends it, with this code.
    Close(u16),
    /// Not all is here yet. At least this many bytes are missing.
    Wait(usize),
}

impl Reader {
    pub fn read(&mut self, input: &mut BytesMut, most: usize) -> Result<Came, Why> {
        loop {
            let (last, kind, mut data) = match piece(input, most)? {
                Ok(piece) => piece,
                Err(missing) => return Ok(Came::Wait(missing)),
            };
            let (kind, data) = match kind {
                CLOSE => return close(&data).map(Came::Close),
                PING => return Ok(Came::Ping(data.freeze())),
                PONG => return Ok(Came::Pong),
                TEXT | BINARY if self.whole.is_some() => {
                    return Err(Why(1002, "A new frame began inside another."));
                }
                TEXT | BINARY if last => (kind, data),
                TEXT | BINARY => {
                    self.whole = Some((kind, data));
                    continue;
                }
                0 => {
                    let Some((kind, mut whole)) = self.whole.take() else {
                        return Err(Why(1002, "A frame goes on that never began."));
                    };
                    if whole.len() + data.len() > most {
                        return Err(TOO_LARGE);
                    }
                    whole.put(&mut data);
                    if !last {
                        self.whole = Some((kind, whole));
                        continue;
                    }
                    (kind, whole)
                }
                _ => return Err(Why(1002, "There is no such frame.")),
            };
            let text = kind == TEXT;
            if text && std::str::from_utf8(&data).is_err() {
                return Err(Why(1007, "Text has to be UTF-8."));
            }
            return Ok(Came::Frame(Frame { text, data: data.freeze() }));
        }
    }
}

const TOO_LARGE: Why = Why(1009, "This is larger than what is taken here.");

type Piece = (bool, u8, BytesMut);

/// Takes one piece off the front, or says how much of it is missing.
fn piece(input: &mut BytesMut, most: usize) -> Result<Result<Piece, usize>, Why> {
    let [first, second, ..] = input[..] else { return Ok(Err(2)) };
    let (last, kind) = (first & 0x80 != 0, first & 0x0f);
    if first & 0x70 != 0 {
        return Err(Why(1002, "This uses an extension that was not agreed on."));
    }
    if second & 0x80 == 0 {
        return Err(Why(1002, "What a page sends has to be masked."));
    }
    let short = usize::from(second & 0x7f);
    if kind >= CLOSE && (!last || short > 125) {
        return Err(Why(1002, "A control frame is short and in one piece."));
    }
    let head = match short {
        126 => 4,
        127 => 10,
        _ => 2,
    };
    if input.len() < head + 4 {
        return Ok(Err(head + 4 - input.len()));
    }
    let size = match short {
        126 => u64::from(u16::from_be_bytes([input[2], input[3]])),
        127 => (&input[2..10]).get_u64(),
        short => short as u64,
    };
    // Also catches what does not fit in a `usize`, and before any of it is kept.
    if size > most as u64 {
        return Err(TOO_LARGE);
    }
    let all = head + 4 + size as usize;
    if input.len() < all {
        return Ok(Err(all - input.len()));
    }
    let mask = [input[head], input[head + 1], input[head + 2], input[head + 3]];
    let mut data = input.split_to(all);
    data.advance(head + 4);
    unmask(&mut data, mask);
    Ok(Ok((last, kind, data)))
}

fn unmask(data: &mut [u8], mask: [u8; 4]) {
    let [a, b, c, d] = mask;
    let wide = u64::from_ne_bytes([a, b, c, d, a, b, c, d]);
    let (words, rest) = data.as_chunks_mut::<8>();
    for word in words {
        *word = (u64::from_ne_bytes(*word) ^ wide).to_ne_bytes();
    }
    for (byte, mask) in rest.iter_mut().zip([a, b, c, d, a, b, c, d]) {
        *byte ^= mask;
    }
}

/// The code the other side gave. 1005 stands for none.
fn close(data: &[u8]) -> Result<u16, Why> {
    match data {
        [] => Ok(1005),
        [a, b, reason @ ..] => {
            let code = u16::from_be_bytes([*a, *b]);
            let known = matches!(code, 1000..=1003 | 1007..=1014 | 3000..=4999);
            match known && std::str::from_utf8(reason).is_ok() {
                true => Ok(code),
                false => Err(Why(1002, "This is not a reason to close.")),
            }
        }
        _ => Err(Why(1002, "This is not a reason to close.")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sent(first: u8, data: &[u8]) -> BytesMut {
        let mut out = BytesMut::new();
        write(&mut out, 0, data);
        out[0] = first;
        out[1] |= 0x80;
        let head = out.len() - data.len();
        let mask = [1, 2, 3, 4];
        let mut data = data.to_vec();
        unmask(&mut data, mask);
        out.truncate(head);
        out.extend_from_slice(&mask);
        out.extend_from_slice(&data);
        out
    }

    #[test]
    fn frames_of_every_size_come_through() {
        for size in [0, 1, 7, 8, 9, 125, 126, 127, 65_535, 65_536, 100_000] {
            let data = vec![b'x'; size];
            let mut input = sent(0x81, &data);
            let whole = input.clone();
            assert_eq!(
                Reader::default().read(&mut input, 100_000),
                Ok(Came::Frame(String::from_utf8(data).unwrap().into()))
            );
            assert!(input.is_empty());
            // However it is cut, nothing is taken before all is there.
            for cut in [1, 2, 5, whole.len() - 1] {
                let mut some = BytesMut::from(&whole[..cut.min(whole.len() - 1)]);
                let came = Reader::default().read(&mut some, 100_000);
                assert!(matches!(came, Ok(Came::Wait(missing)) if missing > 0));
            }
        }
    }

    #[test]
    fn pieces_are_put_together_around_a_ping() {
        let mut input = sent(0x01, b"hel");
        input.unsplit(sent(0x89, b"?"));
        input.unsplit(sent(0x80, b"lo"));
        let mut reader = Reader::default();
        assert_eq!(reader.read(&mut input, 10), Ok(Came::Ping(Bytes::from_static(b"?"))));
        assert_eq!(reader.read(&mut input, 10), Ok(Came::Frame("hello".into())));
    }

    #[test]
    fn what_breaks_the_rules_is_refused() {
        let code =
            |first, data: &[u8]| Reader::default().read(&mut sent(first, data), 10).unwrap_err().0;
        assert_eq!(code(0xc1, b"x"), 1002); // an extension
        assert_eq!(code(0x83, b"x"), 1002); // no such kind
        assert_eq!(code(0x80, b"x"), 1002); // goes on from nothing
        assert_eq!(code(0x09, b"x"), 1002); // a ping in pieces
        assert_eq!(code(0x81, b"\xff"), 1007);
        assert_eq!(code(0x81, &[b'x'; 11]), 1009);
        assert_eq!(code(0x88, &[3, 237]), 1002); // 1005 is never sent
        let mut plain = BytesMut::new();
        write(&mut plain, TEXT, b"x");
        assert_eq!(Reader::default().read(&mut plain, 10).unwrap_err().0, 1002);
        // The largest size there is, of which nothing follows.
        let mut huge =
            BytesMut::from(&[0x82, 0xff, 255, 255, 255, 255, 255, 255, 255, 255, 0, 0, 0, 0][..]);
        assert_eq!(Reader::default().read(&mut huge, 10).unwrap_err().0, 1009);
        // Too large only when put together.
        let mut input = sent(0x02, &[0; 8]);
        input.unsplit(sent(0x80, &[0; 8]));
        assert_eq!(Reader::default().read(&mut input, 10).unwrap_err().0, 1009);
    }
}
