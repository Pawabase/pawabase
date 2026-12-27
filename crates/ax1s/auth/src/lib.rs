//! Everything for knowing who someone is. Each part works alone, and all of them together make
//! an `Auth` for an app with `ax1s-http`.
//!
//! | | |
//! | --- | --- |
//! | [`Passwords`] | Argon2id, rules, and hashes from older systems |
//! | [`Sessions`] | who is signed in and where, ended at once |
//! | [`Codes`], [`Links`] | what is sent by e-mail or text message, and works once |
//! | [`Totp`], [`Recovery`] | authenticator apps, and codes on paper |
//! | [`Passkeys`] | a finger, a face or a security key |
//! | [`Pairing`] | a television or a command line, with the phone |
//! | `OAuth` | Google, GitHub, Apple, and any with OpenID Connect |
//! | [`Tokens`], [`Refresh`], `RemoteKeys` | signed tokens, yours and those of others |
//! | [`ApiKeys`], [`Signature`] | programs and servers |
//! | [`Grants`], [`Roles`] | what someone may do |
//! | [`Throttle`] | an end to guessing |
//!
//! All of them keep what they need in a [`Store`]: memory, Redis, Postgres, MySQL or SQLite.
//!
//! ```
//! # tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap().block_on(async {
//! use ax1s_auth::{Passwords, Session, Sessions, Store};
//!
//! let hash = Passwords::new().hash("lamp river seven").await?;
//! let sessions = Sessions::new(&Store::memory());
//! let (session, token) = sessions.start(Session::of(42)).await?;
//! # ax1s_core::Result::<()>::Ok(()) }).unwrap();
//! ```

mod codes;
mod grants;
mod jwt;
mod key;
mod keys;
#[cfg(feature = "oauth")]
mod oauth;
mod pairing;
mod passkey;
#[cfg(feature = "password")]
mod password;
mod proof;
mod recovery;
mod secret;
mod sessions;
mod signature;
mod store;
mod throttle;
mod totp;
#[cfg(feature = "http")]
mod web;

pub use ax1s_core::{Error, Result};
pub use codes::{Codes, Links};
pub use grants::{Grants, Roles};
#[cfg(feature = "oauth")]
pub use jwt::RemoteKeys;
pub use jwt::{Claims, Pair, PublicKey, Refresh, SignedToken, SigningKey, Tokens};
pub use key::Key;
pub use keys::{ApiKey, ApiKeys};
#[cfg(feature = "oauth")]
pub use oauth::{Away, Back, Breaches, Came, OAuth, Profile, Provider, ProviderTokens};
pub use pairing::{NewDevice, Pairing};
pub use passkey::{
    CheckedPasskey, NewPasskey, PASSKEY_JS, Passkey, PasskeyAnswer, PasskeySite, Passkeys,
    ReadPasskey, UsedPasskey,
};
#[cfg(feature = "password")]
pub use password::{Passwords, Right, Rules};
pub use proof::Proof;
pub use recovery::Recovery;
pub use secret::Secret;
pub use sessions::{Session, Sessions};
pub use signature::Signature;
pub use store::{Answer, Backend, FOREVER, Record, Store};
pub use throttle::Throttle;
pub use totp::{Setup, Totp, base32, hotp_code, totp_code};
#[cfg(feature = "http")]
pub use web::{Auth, By, Guard, Halfway, Settings, SignIn, SignedIn, SignedOut, Visit, Who};

/// The examples of the README are tested too.
#[cfg(all(doctest, feature = "http", feature = "password", feature = "oauth", feature = "db"))]
#[doc = include_str!("../README.md")]
pub struct Readme;
