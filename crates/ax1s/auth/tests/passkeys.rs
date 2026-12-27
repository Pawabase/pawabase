//! Passkeys, with a security key made of code.

use ax1s_auth::{NewPasskey, PasskeyAnswer, Passkeys, Proof, Store};
use ax1s_core::Result;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
use ring::{
    digest::{SHA256, digest},
    rand::SystemRandom,
    signature::{ECDSA_P256_SHA256_ASN1_SIGNING, EcdsaKeyPair, Ed25519KeyPair, KeyPair},
};
use serde_json::{Value, json};

enum Pair {
    P256(EcdsaKeyPair),
    Ed25519(Ed25519KeyPair),
}

struct Device {
    pair: Pair,
    id: Vec<u8>,
    domain: &'static str,
    origin: &'static str,
    flags: u8,
    count: u32,
}

const TOUCHED: u8 = 1;
const VERIFIED: u8 = 4;
const NEW: u8 = 64;

fn bytes(value: &[u8]) -> Vec<u8> {
    [&[0x59], &(value.len() as u16).to_be_bytes()[..], value].concat()
}

impl Device {
    fn new(p256: bool) -> Self {
        let random = SystemRandom::new();
        let pair = if p256 {
            let kind = &ECDSA_P256_SHA256_ASN1_SIGNING;
            let der = EcdsaKeyPair::generate_pkcs8(kind, &random).unwrap();
            Pair::P256(EcdsaKeyPair::from_pkcs8(kind, der.as_ref(), &random).unwrap())
        } else {
            let der = Ed25519KeyPair::generate_pkcs8(&random).unwrap();
            Pair::Ed25519(Ed25519KeyPair::from_pkcs8(der.as_ref()).unwrap())
        };
        let id = digest(&SHA256, format!("{:?}", ax1s_core::Id::new()).as_bytes());
        Self {
            pair,
            id: id.as_ref().into(),
            domain: "example.com",
            origin: "https://example.com",
            flags: TOUCHED | VERIFIED,
            count: 0,
        }
    }

    fn cose(&self) -> Vec<u8> {
        match &self.pair {
            Pair::P256(pair) => {
                let (x, y) = pair.public_key().as_ref()[1..].split_at(32);
                [&[0xa5, 1, 2, 3, 0x26, 0x20, 1, 0x21], &bytes(x)[..], &[0x22], &bytes(y)].concat()
            }
            Pair::Ed25519(pair) => {
                let key = bytes(pair.public_key().as_ref());
                [&[0xa4, 1, 1, 3, 0x27, 0x20, 6, 0x21], &key[..]].concat()
            }
        }
    }

    fn data(&self, flags: u8) -> Vec<u8> {
        let domain = digest(&SHA256, self.domain.as_bytes());
        [domain.as_ref(), &[flags], &self.count.to_be_bytes()].concat()
    }

    fn client(&self, kind: &str, options: &Value) -> Vec<u8> {
        json!({ "type": kind, "challenge": options["challenge"], "origin": self.origin })
            .to_string()
            .into_bytes()
    }

    fn make(&self, options: &Value) -> NewPasskey {
        let mut data = self.data(self.flags | NEW);
        data.extend([0; 16]);
        data.extend((self.id.len() as u16).to_be_bytes());
        data.extend(&self.id);
        data.extend(self.cose());
        let object =
            [&b"\xa3\x63fmt\x64none\x67attStmt\xa0\x68authData"[..], &bytes(&data)].concat();
        serde_json::from_value(json!({ "id": B64.encode(&self.id), "response": {
            "clientDataJSON": B64.encode(self.client("webauthn.create", options)),
            "attestationObject": B64.encode(object),
            "transports": ["internal"],
        }}))
        .unwrap()
    }

    fn sign(&mut self, options: &Value, user: &str) -> PasskeyAnswer {
        let client = self.client("webauthn.get", options);
        let data = self.data(self.flags);
        let message = [&data[..], digest(&SHA256, &client).as_ref()].concat();
        let signature = match &self.pair {
            Pair::P256(pair) => {
                pair.sign(&SystemRandom::new(), &message).unwrap().as_ref().to_vec()
            }
            Pair::Ed25519(pair) => pair.sign(&message).as_ref().to_vec(),
        };
        serde_json::from_value(json!({ "id": B64.encode(&self.id), "response": {
            "clientDataJSON": B64.encode(client),
            "authenticatorData": B64.encode(data),
            "signature": B64.encode(signature),
            "userHandle": B64.encode(user),
        }}))
        .unwrap()
    }
}

fn why<T>(result: Result<T>) -> String {
    let error = result.err().expect("this should fail");
    error.source().map_or_else(|| error.code_str().to_owned(), ToString::to_string)
}

#[tokio::test]
async fn made_and_used() -> Result {
    for p256 in [true, false] {
        let passkeys = Passkeys::new(&Store::memory(), "example.com", "Example");
        let mut device = Device::new(p256);
        let options = passkeys.begin(42, "ada@example.com").await?;
        let made = passkeys.add(42, device.make(&options), "Phone").await?;
        assert_eq!(
            why(passkeys.add(42, device.make(&options), "x").await),
            "the question is too old, or was answered already"
        );

        let options = passkeys.ask(None).await?;
        let answer = device.sign(&options, "42");
        let used = passkeys.check(answer.clone()).await?;
        assert_eq!((used.user.as_str(), used.proof), ("42", Proof::Passkey));
        assert_eq!(used.passkey.id, made.id);
        // The same answer again.
        assert_eq!(
            why(passkeys.check(answer).await),
            "the question is too old, or was answered already"
        );

        // The same device twice, and as someone else.
        let options = passkeys.begin(42, "ada@example.com").await?;
        assert_eq!(options["excludeCredentials"][0]["id"], made.id.as_str());
        assert_eq!(why(passkeys.add(42, device.make(&options), "x").await), "known_passkey");
        let options = passkeys.ask(Some("43")).await?;
        assert_eq!(
            why(passkeys.check(device.sign(&options, "42")).await),
            "someone else was asked"
        );
        let options = passkeys.ask(None).await?;
        assert_eq!(
            why(passkeys.check(device.sign(&options, "43")).await),
            "it was made for another user"
        );

        assert!(!passkeys.remove(43, &made.id).await?);
        assert!(passkeys.remove(42, &made.id).await?);
        let options = passkeys.ask(None).await?;
        assert_eq!(why(passkeys.check(device.sign(&options, "42")).await), "unknown_passkey");
    }
    Ok(())
}

#[tokio::test]
async fn what_is_not_right_is_refused() -> Result {
    let passkeys = Passkeys::new(&Store::memory(), "example.com", "Example");
    let mut device = Device::new(true);
    let options = passkeys.begin(1, "ada").await?;
    assert_eq!(why(passkeys.add(2, device.make(&options), "").await), "someone else was asked");
    let options = passkeys.begin(1, "ada").await?;
    passkeys.add(1, device.make(&options), "").await?;

    type Change = fn(&mut Device);
    let good: Change = |d| {
        (d.origin, d.domain, d.flags) = ("https://example.com", "example.com", TOUCHED | VERIFIED);
    };
    let changes: [(&str, Change); 3] = [
        ("the page is not one of `origins`", |d| d.origin = "https://example.com.evil.com"),
        ("it is for another domain", |d| d.domain = "evil.com"),
        ("nobody touched it", |d| d.flags = 0),
    ];
    for (reason, change) in changes {
        change(&mut device);
        let options = passkeys.ask(None).await?;
        assert_eq!(why(passkeys.check(device.sign(&options, "1")).await), reason);
        good(&mut device);
    }
    let mut stranger = Device::new(true);
    stranger.id.clone_from(&device.id);
    let options = passkeys.ask(None).await?;
    let answer = stranger.sign(&options, "1");
    assert_eq!(why(passkeys.check(answer).await), "the signature is wrong");

    // One question cannot be answered with the answer to the other kind.
    let options = passkeys.begin(1, "ada").await?;
    assert!(passkeys.check(device.sign(&options, "1")).await.is_err());

    // Only touched, and then counting: up is fine, back is a copy.
    device.flags = TOUCHED;
    for (count, fine) in [(5, true), (6, true), (6, false), (3, false), (7, true)] {
        device.count = count;
        let options = passkeys.ask(None).await?;
        let used = passkeys.check(device.sign(&options, "1")).await;
        assert_eq!(used.is_ok(), fine, "{count}");
        if let Ok(used) = used {
            assert_eq!(used.proof, Proof::Touch);
        }
    }
    Ok(())
}
