//! The second step, and passkeys with a device made of a few lines.
use crate::common::*;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, Mac};
use pawabase::engine::testing::{Answer, Client};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

fn totp(secret: &str, ahead: i64) -> String {
    let (mut held, mut bits, mut key) = (0u32, 0, vec![]);
    for c in secret.bytes() {
        held = held << 5 | u32::from(if c >= b'A' { c - b'A' } else { c - b'2' + 26 });
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            key.push((held >> bits) as u8);
            held &= (1 << bits) - 1;
        }
    }
    let mut mac = Hmac::<sha1::Sha1>::new_from_slice(&key).unwrap();
    mac.update(&(chrono::Utc::now().timestamp() / 30 + ahead).to_be_bytes());
    let hash = mac.finalize().into_bytes();
    let at = (hash[19] & 15) as usize;
    format!(
        "{:06}",
        (u32::from_be_bytes(hash[at..at + 4].try_into().unwrap()) & 0x7fff_ffff) % 1_000_000
    )
}
/// Turns it on, and gives back the secret and the recovery codes.
async fn enroll(who: &Client) -> (String, Vec<String>) {
    let secret = who.post("/auth/v1/mfa/totp/enroll", Value::Null).await.json()["secret"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(who.post("/auth/v1/mfa/totp/verify", json!({"code": "000000"})).await.status, 400);
    let done = who.post("/auth/v1/mfa/totp/verify", json!({"code": totp(&secret, -1)})).await;
    assert_eq!(done.status, 200, "{}", done.json());
    (secret, serde_json::from_value(done.json()["recovery_codes"].clone()).unwrap())
}

#[tokio::test(flavor = "multi_thread")]
async fn a_password_is_not_enough() {
    let p = quiet("auth_mfa").await;
    let (_, ada) = p.person("ada@example.com").await;
    let (secret, recovery) = enroll(&ada).await;
    assert_eq!(recovery.len(), 10);
    let ask = async || {
        let a = p.sign_in("ada@example.com", PASSWORD).await.json();
        assert!(a["mfa_required"] == true && a.get("access_token").is_none(), "{a}");
        a["mfa_token"].as_str().unwrap().to_owned()
    };
    let answer = async |token: &str, code: &str| -> Answer {
        p.client
            .post("/auth/v1/token", json!({"grant_type": "mfa", "mfa_token": token, "code": code}))
            .await
    };
    let token = ask().await;
    assert_eq!(
        answer(&token, &totp(&secret, -1)).await.status,
        400,
        "the code that turned it on works again"
    );
    let right = totp(&secret, 0);
    // of the same code at the same time, one works
    let (one, two) = (ask().await, ask().await);
    let answers = futures::future::join(answer(&one, &right), answer(&two, &right)).await;
    let good = [&answers.0, &answers.1].into_iter().filter(|a| a.status == 200).collect::<Vec<_>>();
    assert_eq!(good.len(), 1);
    let session = good[0].json();
    assert_eq!(p.app.keys().caller(session["access_token"].as_str().unwrap()).unwrap().aal, "aal2");
    // a recovery code, once
    assert_eq!(answer(&ask().await, &recovery[0].to_uppercase()).await.status, 200);
    assert_eq!(answer(&ask().await, &recovery[0]).await.status, 400);
    assert_eq!(p.count("SELECT count(*) FROM auth.recovery_codes WHERE hash LIKE '%-%'").await, 0);
    // a session from before cannot take the second step away, nor change how one signs in
    assert_eq!(
        p.token(&session)
            .post("/auth/v1/mfa/recovery-codes", json!({"code": recovery[1]}))
            .await
            .status,
        400
    );
    let user = ada
        .ask(
            "PATCH",
            "/auth/v1/user",
            json!({"password": "taken over", "current_password": PASSWORD}),
        )
        .await;
    assert_eq!(code(&user), "mfa_needed");
    assert_eq!(ada.post("/auth/v1/mfa/totp/enroll", Value::Null).await.status, 403);
    // tries are counted over all sign-ins
    let mut last = 0;
    for i in 0..12 {
        let mut from = p.client.clone();
        from.ip = format!("198.51.100.{i}");
        let asked = from
            .post("/auth/v1/token", json!({"email": "ada@example.com", "password": PASSWORD}))
            .await
            .json();
        last = from
            .post(
                "/auth/v1/token",
                json!({"grant_type": "mfa", "mfa_token": asked["mfa_token"], "code": "000000"}),
            )
            .await
            .status
            .as_u16();
    }
    assert_eq!(last, 429);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_project_can_ask_everyone_for_it() {
    let p = quiet("auth_mfa_all").await;
    p.person("ada@example.com").await;
    p.set(json!({"mfa": {"required": true}})).await;
    let asked = p.sign_in("ada@example.com", PASSWORD).await;
    assert_eq!((asked.status.as_u16(), code(&asked)), (403, "mfa_setup_required".into()));
    let token = asked.json()["details"]["mfa_token"].clone();
    let begun = p
        .client
        .post("/auth/v1/mfa/setup/start", json!({"mfa_token": token, "method": "totp"}))
        .await
        .json();
    let done = p
        .client
        .post(
            "/auth/v1/mfa/setup/complete",
            json!({"mfa_token": token, "code": totp(begun["secret"].as_str().unwrap(), 0)}),
        )
        .await;
    assert!(
        done.status == 200
            && done.json()["access_token"].is_string()
            && done.json()["recovery_codes"].as_array().unwrap().len() == 10,
        "{}",
        done.json()
    );
    assert_eq!(
        p.client
            .post("/auth/v1/mfa/setup/start", json!({"mfa_token": token, "method": "totp"}))
            .await
            .status,
        400
    );
}

/// A device that holds one key.
struct Device {
    id: Vec<u8>,
    handle: String,
    origin: &'static str,
    counter: u32,
}
impl Device {
    fn client_data(&self, kind: &str, challenge: &Value) -> Vec<u8> {
        json!({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": false})
            .to_string()
            .into_bytes()
    }
    fn about(&self, flags: u8) -> Vec<u8> {
        [&Sha256::digest("app.example.com")[..], &[flags], &self.counter.to_be_bytes()].concat()
    }
    fn make(&self, challenge: &Value) -> Value {
        let point = |text: &str| URL_SAFE_NO_PAD.decode(text).unwrap();
        let key = [
            &[0xa5, 1, 2, 3, 0x26, 0x20, 1, 0x21, 0x58, 32][..],
            &point(KEY_X),
            &[0x22, 0x58, 32],
            &point(KEY_Y),
        ]
        .concat();
        let data = [
            &self.about(0x45)[..],
            &[0; 16],
            &(self.id.len() as u16).to_be_bytes(),
            &self.id,
            &key,
        ]
        .concat();
        let object = [
            &b"\xa3\x63fmt\x64none\x67attStmt\xa0\x68authData\x58"[..],
            &[data.len() as u8],
            &data,
        ]
        .concat();
        json!({"id": b64(&self.id), "rawId": b64(&self.id), "type": "public-key", "response": {"clientDataJSON": b64(&self.client_data("webauthn.create", challenge)), "attestationObject": b64(&object), "transports": ["internal"]}, "clientExtensionResults": {}})
    }
    fn sign(&self, challenge: &Value, flags: u8) -> Value {
        let (data, about) = (self.client_data("webauthn.get", challenge), self.about(flags));
        let raw = jsonwebtoken::crypto::sign(
            &[&about[..], &Sha256::digest(&data)].concat(),
            &jsonwebtoken::EncodingKey::from_ec_pem(KEY.as_bytes()).unwrap(),
            jsonwebtoken::Algorithm::ES256,
        )
        .unwrap();
        let raw = URL_SAFE_NO_PAD.decode(raw).unwrap();
        let number = |half: &[u8]| {
            let mut n = half.iter().copied().skip_while(|b| *b == 0).collect::<Vec<u8>>();
            if n[0] > 127 {
                n.insert(0, 0);
            }
            [&[2, n.len() as u8][..], &n].concat()
        };
        let both = [number(&raw[..32]), number(&raw[32..])].concat();
        json!({"id": b64(&self.id), "rawId": b64(&self.id), "type": "public-key", "response": {"clientDataJSON": b64(&data), "authenticatorData": b64(&about), "signature": b64(&[&[0x30, both.len() as u8][..], &both].concat()), "userHandle": b64(self.handle.as_bytes())}, "clientExtensionResults": {}})
    }
}
#[tokio::test(flavor = "multi_thread")]
async fn passkeys() {
    let p = quiet("auth_passkeys").await;
    let (_, ada) = p.person("ada@example.com").await;
    assert_eq!(
        code(&ada.post("/auth/v1/passkeys/register/options", json!({})).await),
        "passkeys_disabled"
    );
    p.set(json!({"methods": {"passkeys": true}})).await;
    let begun = ada.post("/auth/v1/passkeys/register/options", json!({})).await.json();
    let options = &begun["options"];
    assert_eq!(
        (
            &options["rp"]["id"],
            &options["authenticatorSelection"]["residentKey"],
            &options["authenticatorSelection"]["userVerification"]
        ),
        (&json!("app.example.com"), &json!("required"), &json!("required"))
    );
    let mut device = Device {
        id: vec![7; 32],
        handle: options["user"]["id"].as_str().unwrap().into(),
        origin: "https://app.example.com",
        counter: 1,
    };
    // someone else cannot finish it
    let (_, bob) = p.person("bob@example.com").await;
    let other = ada.post("/auth/v1/passkeys/register/options", json!({})).await.json();
    assert_eq!(bob.post("/auth/v1/passkeys/register/verify", json!({"ticket": other["ticket"], "credential": device.make(&other["options"]["challenge"])})).await.status, 400);
    let made = ada.post("/auth/v1/passkeys/register/verify", json!({"ticket": begun["ticket"], "credential": device.make(&options["challenge"]), "name": "Laptop"})).await;
    assert_eq!(
        (made.status.as_u16(), &made.json()["passkey"]["name"]),
        (201, &json!("Laptop")),
        "{}",
        made.json()
    );

    let ask = async || {
        p.client
            .post("/auth/v1/passkeys/authenticate/options", json!({"email": "nobody@example.com"}))
            .await
            .json()
    };
    let answer = async |ticket: &Value, credential: Value| {
        p.client
            .post(
                "/auth/v1/passkeys/authenticate/verify",
                json!({"ticket": ticket, "credential": credential}),
            )
            .await
    };
    device.counter = 2;
    let asked = ask().await;
    let credential = device.sign(&asked["options"]["challenge"], 0x05);
    let session = answer(&asked["ticket"], credential.clone()).await;
    assert_eq!(session.json()["user"]["email"], "ada@example.com", "{}", session.json());
    assert_eq!(
        p.app.keys().caller(session.json()["access_token"].as_str().unwrap()).unwrap().aal,
        "aal2"
    );
    assert_eq!(answer(&asked["ticket"], credential).await.status, 400, "twice");
    // a copy whose count is behind, a page elsewhere, a device nobody unlocked, a key said to be someone else's
    let fails = async |device: &Device, flags: u8, why: &str| {
        let asked = ask().await;
        assert_eq!(
            answer(&asked["ticket"], device.sign(&asked["options"]["challenge"], flags))
                .await
                .status,
            400,
            "{why}"
        );
    };
    fails(&device, 0x05, "an old count").await;
    device.counter = 9;
    fails(&device, 0x01, "not unlocked").await;
    device.origin = "https://evil.example";
    fails(&device, 0x05, "another page").await;
    device.origin = "https://app.example.com";
    let handle = std::mem::replace(&mut device.handle, "someone-else".into());
    fails(&device, 0x05, "another person").await;
    device.handle = handle;
    let asked = ask().await;
    assert_eq!(
        answer(&asked["ticket"], device.sign(&asked["options"]["challenge"], 0x05)).await.status,
        200
    );
    let id =
        ada.get("/auth/v1/passkeys").await.json()["data"][0]["id"].as_str().unwrap().to_owned();
    assert_eq!(
        bob.ask("DELETE", &format!("/auth/v1/passkeys/{id}"), Value::Null).await.status,
        404
    );
    assert_eq!(
        ada.ask("DELETE", &format!("/auth/v1/passkeys/{id}"), Value::Null).await.status,
        204
    );
    fails(&device, 0x05, "a removed one").await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_remembered_device_is_not_asked_again() {
    let p = quiet("auth_remember").await;
    let (_, ada) = p.person("ada@example.com").await;
    let (_, recovery) = enroll(&ada).await;
    let sign_in =
        json!({"grant_type": "password", "email": "ada@example.com", "password": PASSWORD});
    let finish = async |code: &str| {
        let token =
            p.client.post("/auth/v1/token", sign_in.clone()).await.json()["mfa_token"].clone();
        let body =
            json!({"grant_type": "mfa", "mfa_token": token, "code": code, "remember_device": true});
        p.client.post("/auth/v1/token", body).await.json()
    };
    let off = finish(&recovery[0]).await;
    assert!(off["access_token"].is_string() && off.get("device_id").is_none(), "{off}");

    p.set(json!({"devices": {"remember_days": 7}})).await;
    let device = finish(&recovery[1]).await["device_id"].as_str().unwrap().to_owned();
    let known = p.client.header("x-device-id", &device);
    let session = known.post("/auth/v1/token", sign_in.clone()).await.json();
    assert!(session["access_token"].is_string(), "{session}");
    // it is not as good as having shown it now
    let me = p.token(&session);
    assert_eq!(me.get("/auth/v1/user").await.json()["aal"], "aal1");
    let other = p.client.header("x-device-id", "some-other-device-00");
    assert_eq!(other.post("/auth/v1/token", sign_in.clone()).await.json()["mfa_required"], true);
    // the days are over
    p.run("UPDATE auth.devices SET trusted_until = now()").await;
    assert_eq!(known.post("/auth/v1/token", sign_in).await.json()["mfa_required"], true);
}
