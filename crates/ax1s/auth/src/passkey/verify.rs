//! What an authenticator says, and whether that is right.

use super::cbor::Cbor;
use crate::{
    jwt::PublicKey,
    secret::{decode, encode},
};
use ring::signature::{ECDSA_P256_SHA256_ASN1, UnparsedPublicKey};
use serde::Deserialize;

/// What the browser says about the question.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct Client {
    #[serde(rename = "type")]
    pub kind: String,
    pub challenge: String,
    pub origin: String,
    #[serde(default)]
    pub cross_origin: bool,
}

/// What the authenticator says.
pub(super) struct Said<'a> {
    /// The hash of the domain.
    pub domain: &'a [u8],
    pub present: bool,
    /// A finger, a face or a PIN was asked for.
    pub verified: bool,
    /// It can move to another device of the same person.
    pub can_move: bool,
    pub count: u32,
    pub new: Option<New<'a>>,
}

/// A passkey that was just made.
pub(super) struct New<'a> {
    pub id: &'a [u8],
    pub key: Cose,
}

impl<'a> Said<'a> {
    pub fn read(bytes: &'a [u8]) -> Option<Self> {
        let (domain, rest) = bytes.split_at_checked(32)?;
        let (flags, rest) = rest.split_first()?;
        let (count, rest) = rest.split_first_chunk::<4>()?;
        let flag = |bit: u8| flags & 1 << bit != 0;
        let new = if flag(6) {
            let (_model, rest) = rest.split_at_checked(16)?;
            let (length, rest) = rest.split_first_chunk::<2>()?;
            let (id, rest) = rest.split_at_checked(u16::from_be_bytes(*length).into())?;
            Some(New { id, key: Cose::read(rest)? })
        } else {
            None
        };
        Some(Self {
            domain,
            present: flag(0),
            verified: flag(2),
            can_move: flag(3),
            count: u32::from_be_bytes(*count),
            new,
        })
    }
}

/// The answer to a new passkey is packed once more.
pub(super) fn unpack(attestation: &[u8]) -> Option<&[u8]> {
    Cbor::read(attestation)?.0.get(&Cbor::Text("authData"))?.bytes()
}

/// The public key of a passkey.
pub(super) enum Cose {
    Plain(PublicKey),
    P256(Vec<u8>),
}

impl Cose {
    fn read(bytes: &[u8]) -> Option<Self> {
        let (map, _) = Cbor::read(bytes)?;
        let get = |name: i64| map.get(&Cbor::Int(name));
        let bytes = |name: i64| get(name)?.bytes();
        match (get(1)?.int()?, get(3)?.int()?) {
            (2, -7) if get(-1)?.int()? == 1 => match PublicKey::p256(bytes(-2)?, bytes(-3)?)? {
                PublicKey::P256(point) => Some(Self::P256(point)),
                _ => None,
            },
            (1, -8) if get(-1)?.int()? == 6 && bytes(-2)?.len() == 32 => {
                Some(Self::Plain(PublicKey::Ed25519(bytes(-2)?.into())))
            }
            (3, -257) => Some(Self::Plain(PublicKey::rsa(bytes(-1)?.into(), bytes(-2)?.into()))),
            _ => None,
        }
    }

    pub fn check(&self, message: &[u8], signed: &[u8]) -> bool {
        match self {
            // Here the two numbers of a signature are packed, and in tokens they are not.
            Self::P256(point) => UnparsedPublicKey::new(&ECDSA_P256_SHA256_ASN1, point)
                .verify(message, signed)
                .is_ok(),
            Self::Plain(key) => key.check(message, signed),
        }
    }

    /// As a text for the store.
    pub fn to_text(&self) -> String {
        match self {
            Self::P256(point) => format!("p256.{}", encode(point)),
            Self::Plain(PublicKey::Ed25519(key)) => format!("ed25519.{}", encode(key)),
            Self::Plain(PublicKey::Rsa { n, e }) => format!("rsa.{}.{}", encode(n), encode(e)),
            Self::Plain(_) => unreachable!("only these are read"),
        }
    }

    pub fn from_text(text: &str) -> Option<Self> {
        let mut parts = text.split('.');
        let kind = parts.next()?;
        let mut next = || decode(parts.next()?);
        match kind {
            "p256" => Some(Self::P256(next()?)),
            "ed25519" => Some(Self::Plain(PublicKey::Ed25519(next()?))),
            "rsa" => Some(Self::Plain(PublicKey::rsa(next()?, next()?))),
            _ => None,
        }
    }
}
