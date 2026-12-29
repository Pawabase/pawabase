//! How a call is handed to the runner. `runners/javascript/src/index.js` reads what is written here, so the two
//! must be changed together, and `runner.wasm` built again.

use bytes::Bytes;

/// Writes a call as the runner reads it: two lengths, then the head, the code and the body.
///
/// ```text
/// | length of head, 4 bytes | length of code, 4 bytes | head (JSON) | code | body |
/// ```
///
/// The lengths have their highest byte first. The code goes as it is: as JSON, a large one would
/// take twice as long to read.
pub fn pack(head: &serde_json::Value, code: &str, body: &[u8]) -> Bytes {
    let head = head.to_string();
    let mut out = Vec::with_capacity(8 + head.len() + code.len() + body.len());
    out.extend((head.len() as u32).to_be_bytes());
    out.extend((code.len() as u32).to_be_bytes());
    for part in [head.as_bytes(), code.as_bytes(), body] {
        out.extend(part);
    }
    out.into()
}
