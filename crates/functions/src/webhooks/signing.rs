//! Signatures as Standard Webhooks has them (standardwebhooks.com), for what is sent and what comes in.

use base64::{Engine, engine::general_purpose::{STANDARD, STANDARD_NO_PAD}};
use hmac::{Hmac, Mac, digest::KeyInit};
use sha2::Sha256;

const PREFIX: &str = "whsec_";
pub fn new_secret() -> String { format!("{PREFIX}{}", STANDARD.encode(rand::random::<[u8; 32]>())) }
fn key_of(secret: &str) -> Vec<u8> { STANDARD_NO_PAD.decode(secret.trim_start_matches(PREFIX).trim_end_matches('=')).unwrap_or_else(|_| secret.as_bytes().to_vec()) }
pub fn hmac<M: Mac + KeyInit>(key: &[u8], parts: &[&[u8]]) -> Vec<u8> {
    let mut mac = <M as Mac>::new_from_slice(key).expect("a key of any length");
    for part in parts { mac.update(part); }
    mac.finalize().into_bytes().to_vec()
}
/// One entry of `webhook-signature`.
pub fn signed(secret: &str, id: &str, at: i64, body: &[u8]) -> String { format!("v1,{}", STANDARD.encode(hmac::<Hmac<Sha256>>(&key_of(secret), &[format!("{id}.{at}.").as_bytes(), body]))) }

#[cfg(test)]
mod tests {
    // the example the Standard Webhooks libraries test themselves with
    #[test]
    fn as_others_sign() {
        let made = super::signed("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, br#"{"test": 2432232314}"#);
        assert_eq!(made, "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=");
    }
}
