//! Codes from authenticator apps.

use crate::{
    Key, Store, Throttle,
    secret::{Secret, random, same},
    store::{FOREVER, after, now},
};
use ax1s_core::{Error, OrError, Result};
use ring::hmac;
use serde::{Deserialize, Serialize};
use std::time::Duration;

/// Codes from authenticator apps: six digits that are new every 30 seconds.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Key, Store, Totp, totp_code};
///
/// let totp = Totp::new(&Store::memory(), &Key::random(), "Acme");
/// let setup = totp.begin(42, "ada@example.com").await?;
/// // show setup.qr() for the phone, and setup.secret for typing it; then ask for a code:
/// # let code = totp_code(setup.bytes(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs());
/// totp.confirm(42, &code).await?;
/// assert!(totp.on(42).await?);
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// Every code works once, also within its 30 seconds. Guessing ends after five wrong ones. The
/// secrets are locked with your [`Key`].
#[derive(Clone)]
pub struct Totp {
    store: Store,
    key: Key,
    issuer: String,
    guesses: Throttle,
}

/// What a phone needs to make codes.
#[derive(Debug, Clone, Serialize)]
pub struct Setup {
    /// For typing it into the app.
    pub secret: Secret,
    /// For a link on the phone itself, and in the picture.
    pub uri: Secret,
    #[serde(skip)]
    bytes: Vec<u8>,
}

impl Setup {
    /// The secret itself.
    pub fn bytes(&self) -> &[u8] {
        &self.bytes
    }

    /// The picture to scan, as SVG.
    #[cfg(feature = "qr")]
    pub fn qr(&self) -> String {
        svg(self.uri.show())
    }
}

/// A picture of a text for phones to scan, as SVG. Empty when the text is too long for one.
#[cfg(feature = "qr")]
pub(crate) fn svg(text: &str) -> String {
    use std::fmt::Write;
    let Ok(code) = qrcodegen::QrCode::encode_text(text, qrcodegen::QrCodeEcc::Medium) else {
        return String::new();
    };
    let mut path = String::new();
    for y in 0..code.size() {
        for x in (0..code.size()).filter(|x| code.get_module(*x, y)) {
            let _ = write!(path, "M{},{}h1v1h-1z", x + 4, y + 4);
        }
    }
    let size = code.size() + 8;
    format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 {size} {size}\" \
         shape-rendering=\"crispEdges\"><path fill=\"#fff\" d=\"M0,0h{size}v{size}h-{size}z\"/>\
         <path d=\"{path}\"/></svg>"
    )
}

#[derive(Serialize, Deserialize)]
struct Kept {
    secret: String,
    /// The 30 seconds of the last code that was used. That one and older ones are over.
    last: u64,
}

const STEP: u64 = 30;

fn name(user: &str, ready: bool) -> String {
    format!("{}:{user}", if ready { "totp" } else { "totp-new" })
}

fn wrong() -> Error {
    Error::unauthorized("This code is wrong or was used already.").code("wrong_code")
}

impl Totp {
    /// The issuer is the name of your app, which people see in theirs.
    pub fn new(store: &Store, key: &Key, issuer: &str) -> Self {
        let guesses = Throttle::new(store, "totp", 5, "5m");
        Self { store: store.clone(), key: key.clone(), issuer: issuer.into(), guesses }
    }

    /// Makes a secret for this user. It counts from [`Totp::confirm`] on: until then, one from
    /// before stays.
    pub async fn begin(&self, user: impl ToString, account: &str) -> Result<Setup> {
        let user = user.to_string();
        let bytes: [u8; 20] = random();
        let kept = Kept { secret: self.key.seal("totp", &user, &bytes), last: 0 };
        let ends = after(Duration::from_secs(3600));
        self.store.put(&name(&user, false), "", ends, &kept).await?;

        let secret = base32(&bytes);
        let escape = |text: &str| {
            let text: String = form_urlencoded::byte_serialize(text.as_bytes()).collect();
            text.replace('+', "%20")
        };
        let issuer = escape(&self.issuer);
        let account = escape(account);
        let uri = Secret::new(format!(
            "otpauth://totp/{issuer}:{account}?secret={secret}&issuer={issuer}"
        ));
        Ok(Setup { secret: Secret::new(secret), uri, bytes: bytes.into() })
    }

    /// Turns it on, with a first code that shows that the phone is ready.
    pub async fn confirm(&self, user: impl ToString, code: &str) -> Result {
        let user = user.to_string();
        let kept = self.try_code(&user, code, false).await?;
        self.store.put(&name(&user, true), "", FOREVER, &kept).await?;
        self.store.remove(&name(&user, false)).await.map(drop)
    }

    /// Whether this is the code of now, or of 30 seconds before or after.
    pub async fn check(&self, user: impl ToString, code: &str) -> Result {
        self.try_code(&user.to_string(), code, true).await.map(drop)
    }

    async fn try_code(&self, user: &str, code: &str, ready: bool) -> Result<Kept> {
        self.guesses.hit(user).await?;
        let code: String = code.chars().filter(|c| !c.is_whitespace()).collect();
        let now = now() as u64 / 1000 / STEP;
        loop {
            let found = self.store.get::<Kept>(&name(user, ready)).await?;
            let (mut kept, record) = found
                .or_unauthorized("There is no authenticator app yet.")
                .map_err(|error| error.code("no_app"))?;
            let secret = self.key.open("totp", user, &kept.secret)?;
            // All three are looked at, whichever fits.
            let fits = |step: &u64| same(hotp_code(&secret, *step), &code) && *step > kept.last;
            let step = [now - 1, now, now + 1].into_iter().filter(fits).min().ok_or_else(wrong)?;
            kept.last = step;
            if self.store.change(&record, &kept).await? {
                self.guesses.reset(user).await?;
                return Ok(kept);
            }
        }
    }

    /// Whether this user has an app.
    pub async fn on(&self, user: impl ToString) -> Result<bool> {
        Ok(self.store.get::<Kept>(&name(&user.to_string(), true)).await?.is_some())
    }

    /// Turns it off.
    pub async fn remove(&self, user: impl ToString) -> Result {
        self.store.remove(&name(&user.to_string(), true)).await.map(drop)
    }
}

/// The code of an authenticator app at a time, in seconds since 1970 (RFC 6238).
pub fn totp_code(secret: &[u8], seconds: u64) -> String {
    hotp_code(secret, seconds / STEP)
}

/// The code of a token that counts (RFC 4226).
pub fn hotp_code(secret: &[u8], count: u64) -> String {
    let key = hmac::Key::new(hmac::HMAC_SHA1_FOR_LEGACY_USE_ONLY, secret);
    let hash = hmac::sign(&key, &count.to_be_bytes());
    let hash = hash.as_ref();
    let at = usize::from(hash[19] & 15);
    let number = u32::from_be_bytes([hash[at] & 127, hash[at + 1], hash[at + 2], hash[at + 3]]);
    format!("{:06}", number % 1_000_000)
}

/// Bytes in the letters that authenticator apps take a secret in, without `=` at the end.
pub fn base32(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let mut text = String::new();
    let (mut bits, mut count) = (0u32, 0);
    for byte in bytes {
        bits = bits << 8 | u32::from(*byte);
        count += 8;
        while count >= 5 {
            count -= 5;
            text.push(LETTERS[(bits >> count) as usize & 31] as char);
        }
    }
    if count > 0 {
        text.push(LETTERS[(bits << (5 - count)) as usize & 31] as char);
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_codes_of_the_standard() {
        let secret = b"12345678901234567890";
        for (count, code) in [(0, "755224"), (1, "287082"), (9, "520489")] {
            assert_eq!(hotp_code(secret, count), code);
        }
        for (time, code) in [(59, "287082"), (1_111_111_109, "081804"), (20_000_000_000, "353130")]
        {
            assert_eq!(totp_code(secret, time), code);
        }
        for (text, wanted) in [("f", "MY"), ("foob", "MZXW6YQ"), ("foobar", "MZXW6YTBOI")] {
            assert_eq!(base32(text.as_bytes()), wanted);
        }
    }
}
