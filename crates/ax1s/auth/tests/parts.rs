//! Each part by itself, and what happens when someone tries to cheat.

use ax1s_auth::*;
use ax1s_core::Result;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

fn seconds() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs()
}

fn code<T>(result: Result<T>) -> String {
    result.err().expect("this should fail").code_str().to_owned()
}

#[cfg(feature = "password")]
#[tokio::test(flavor = "multi_thread")]
async fn passwords() -> Result {
    let cheap = || Passwords::new().cost("8kb", 1);
    let passwords = cheap();
    let hash = passwords.hash("lamp river seven").await?;
    assert!(hash.starts_with("$argon2id$v=19$m=8,t=1,p=1$"), "{hash}");
    assert_eq!(passwords.check("lamp river seven", Some(&hash)).await?.renewed, None);
    assert_eq!(code(passwords.check("lamp river eight", Some(&hash)).await), "wrong_password");
    assert_eq!(code(passwords.check("lamp river seven", None).await), "wrong_password");
    assert_eq!(code(passwords.check("lamp river seven", Some("")).await), "wrong_password");
    assert_eq!(code(passwords.check(&"x".repeat(2000), Some(&hash)).await), "invalid");
    assert_eq!(passwords.check("x", Some("plain")).await.unwrap_err().status(), 500);

    // Dearer now: it still works, and is renewed.
    let dearer = Passwords::new().cost("16kb", 1);
    let renewed = dearer.check("lamp river seven", Some(&hash)).await?.renewed.unwrap();
    assert_eq!(dearer.check("lamp river seven", Some(&renewed)).await?.renewed, None);

    // With a pepper, also a new one.
    let (old, new) = ("0123456789012345678901234567890123", "abcdefghijabcdefghijabcdefghijabcd");
    let peppered = cheap().pepper(&Key::new(old)?);
    let mixed = peppered.check("lamp river seven", Some(&hash)).await?.renewed.unwrap();
    assert_eq!(peppered.check("lamp river seven", Some(&mixed)).await?.renewed, None);
    assert_eq!(code(peppered.check("wrong", Some(&mixed)).await), "wrong_password");
    let both = cheap().pepper(&Key::new(new)?.older(old)?);
    let newest = both.check("lamp river seven", Some(&mixed)).await?.renewed.unwrap();
    assert_eq!(both.check("lamp river seven", Some(&newest)).await?.renewed, None);
    assert_eq!(cheap().check("x", Some(&newest)).await.unwrap_err().status(), 500);

    // From Django, and from many others.
    let django = "pbkdf2_sha256$1000$c2FsdA$rIOrhZhTHRlk3d0gqKOdwGYXUnEBNpxEOcHzphkuR+8=";
    assert!(passwords.check("lamp river seven", Some(django)).await?.renewed.is_some());
    assert_eq!(code(passwords.check("x", Some(django)).await), "wrong_password");
    #[cfg(feature = "bcrypt")]
    {
        let old = "$2y$05$CCCCCCCCCCCCCCCCCCCCC.E5YPO9kmyuRGyh0XouQYb4YMJKvyOeW";
        assert!(passwords.check("U*U", Some(old)).await?.renewed.is_some());
        assert_eq!(code(passwords.check("U*V", Some(old)).await), "wrong_password");
    }
    assert_eq!(code(passwords.accept("password123456", &[]).await), "weak_password");
    passwords.accept("lamp river seven", &["ada@example.com"]).await?;
    Ok(())
}

#[tokio::test]
async fn codes_end_after_five_tries() -> Result {
    let codes = Codes::new(&Store::memory(), &Key::random());
    let first = codes.make("a", "Ada@example.com").await?;
    assert_eq!(first.show().len(), 6);
    assert_eq!(code(codes.check("b", "ada@example.com", first.show()).await), "wrong_code");
    codes.check("a", "ada@example.com ", &format!(" {} ", first.show())).await?;
    assert_eq!(code(codes.check("a", "ada@example.com", first.show()).await), "wrong_code");

    let second = codes.make("a", "ada@example.com").await?;
    let bad = if second.show() == "000000" { "000001" } else { "000000" };
    for _ in 0..5 {
        assert_eq!(code(codes.check("a", "ada@example.com", bad).await), "wrong_code");
    }
    assert_eq!(code(codes.check("a", "ada@example.com", second.show()).await), "wrong_code");
    for _ in 0..3 {
        codes.make("a", "ada@example.com").await?;
    }
    assert_eq!(code(codes.make("a", "ada@example.com").await), "too_many_tries");
    Ok(())
}

#[tokio::test]
async fn links_open_once() -> Result {
    let links = Links::new(&Store::memory());
    let token = links.make("join", "1h", &("team", 7)).await?;
    assert_eq!(links.look::<(String, i32)>("join", token.show()).await?.1, 7);
    assert_eq!(code(links.open::<(String, i32)>("other", token.show()).await), "old_link");
    links.open::<(String, i32)>("join", token.show()).await?;
    assert_eq!(code(links.open::<(String, i32)>("join", token.show()).await), "old_link");
    Ok(())
}

#[tokio::test]
async fn apps_and_recovery() -> Result {
    let (store, key) = (Store::memory(), Key::random());
    let totp = Totp::new(&store, &key, "Acme & Co");
    let setup = totp.begin(1, "ada@example.com").await?;
    assert!(
        setup.uri.show().starts_with("otpauth://totp/Acme%20%26%20Co:ada%40example.com?secret=")
    );
    #[cfg(feature = "qr")]
    assert!(setup.qr().starts_with("<svg") && setup.qr().ends_with("</svg>"));
    assert!(!totp.on(1).await?);
    assert_eq!(code(totp.check(1, "123456").await), "no_app");

    let now = totp_code(setup.bytes(), seconds());
    totp.confirm(1, &now).await?;
    assert!(totp.on(1).await?);
    // The same code does not work twice, and the next one does.
    assert_eq!(code(totp.check(1, &now).await), "wrong_code");
    totp.check(1, &totp_code(setup.bytes(), seconds() + 30)).await?;
    // Another user cannot use it.
    assert_eq!(code(totp.check(2, &now).await), "no_app");
    for _ in 0..5 {
        let _ = totp.check(1, "000000").await;
    }
    assert_eq!(code(totp.check(1, "000000").await), "too_many_tries");

    let recovery = Recovery::new(&store, &key);
    let codes = recovery.make(1).await?;
    recovery.check(1, &codes[0].show().to_uppercase().replace('-', " ")).await?;
    assert_eq!(code(recovery.check(1, codes[0].show()).await), "wrong_code");
    assert_eq!(code(recovery.check(2, codes[1].show()).await), "wrong_code");
    assert_eq!(recovery.left(1).await?, 9);
    let new = recovery.make(1).await?;
    assert_eq!(code(recovery.check(1, codes[1].show()).await), "wrong_code");
    recovery.check(1, new[1].show()).await?;
    Ok(())
}

#[tokio::test]
async fn api_keys() -> Result {
    let store = Store::memory();
    let keys = ApiKeys::new(&store, "acme_live");
    let (key, text) = keys.make(1, "CI", ["deploy"], None).await?;
    let found = keys.check(text.show()).await?;
    assert_eq!((found.id, found.label.as_str()), (key.id.clone(), "CI"));
    let mut wrong = text.show().to_owned();
    wrong.replace_range(40..41, if &wrong[40..41] == "a" { "b" } else { "a" });
    assert_eq!(code(keys.check(&wrong).await), "wrong_key");
    assert_eq!(keys.list(1).await?[0].id, key.id);
    assert!(!keys.remove(2, &key.id).await?);
    assert!(keys.remove(1, &key.id).await?);
    assert_eq!(code(keys.check(text.show()).await), "wrong_key");

    let (_, short) = keys.make(1, "", ["*"], Some(Duration::from_millis(30))).await?;
    keys.check(short.show()).await?;
    tokio::time::sleep(Duration::from_millis(50)).await;
    assert_eq!(code(keys.check(short.show()).await), "wrong_key");
    Ok(())
}

const SHARED: &str = "0123456789012345678901234567890123";

#[test]
fn tokens() -> Result {
    let rsa = SigningKey::from_pem(include_str!("rsa.pem"))?;
    let kinds = [SigningKey::ed25519(), SigningKey::p256(), rsa, SigningKey::shared(SHARED)?];
    for key in kinds {
        let tokens = Tokens::new("https://a", key.clone()).audience("api");
        let made = tokens.make(Claims::of(7).with("plan", "pro"), "1m")?;
        let claims = tokens.check(made.show())?;
        assert_eq!((claims.sub.as_str(), claims.get::<String>("plan")), ("7", Some("pro".into())));

        // Changed, for someone else, by someone else.
        let mut parts: Vec<&str> = made.show().split('.').collect();
        let other = tokens.make(Claims::of(8), "1m")?;
        parts[1] = other.show().split('.').nth(1).unwrap();
        assert_eq!(code(tokens.check(&parts.join("."))), "wrong_token");
        let elsewhere = Tokens::new("https://b", key.clone()).audience("api");
        assert_eq!(code(elsewhere.check(made.show())), "wrong_token");
        let elsewhere = Tokens::new("https://a", key.clone()).audience("web");
        assert_eq!(code(elsewhere.check(made.show())), "wrong_token");
        let stranger = Tokens::new("https://a", SigningKey::p256()).audience("api");
        assert_eq!(code(stranger.check(made.show())), "wrong_token");

        // A new key, while tokens of the old one last. And as it was kept.
        let newer = Tokens::new("https://a", SigningKey::ed25519()).older(key.clone());
        newer.check(made.show())?;
        if let Some(pem) = key.to_pem() {
            let again = SigningKey::from_pem(&pem.show().replace('\n', "\\n"))?;
            assert_eq!(again.id(), key.id());
            assert_eq!(newer.public()["keys"].as_array().unwrap().len(), 2);
        } else {
            assert_eq!(newer.public()["keys"].as_array().unwrap().len(), 1);
        }
    }
    Ok(())
}

/// The two classic holes: a token that says `none`, and one signed with the public key as if it
/// were a shared secret.
#[test]
fn a_token_does_not_choose_how_it_is_checked() -> Result {
    use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD as B64};
    let key = SigningKey::p256();
    let tokens = Tokens::new("https://a", key.clone());
    let made = tokens.make(Claims::of(1), "1m")?;
    let body = made.show().split('.').nth(1).unwrap();
    let head = |alg: &str| B64.encode(format!(r#"{{"alg":"{alg}","kid":"{}"}}"#, key.id()));
    assert_eq!(code(tokens.check(&format!("{}.{body}.", head("none")))), "wrong_token");

    let public = tokens.public()["keys"][0].to_string();
    let signed = format!("{}.{body}", head("HS256"));
    let mac = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, public.as_bytes());
    let mark = B64.encode(ring::hmac::sign(&mac, signed.as_bytes()));
    assert_eq!(code(tokens.check(&format!("{signed}.{mark}"))), "wrong_token");
    for bad in ["", ".", "..", "a.b.c", "é.é.é", &"a".repeat(100_000)] {
        assert_eq!(code(tokens.check(bad)), "wrong_token");
    }
    Ok(())
}

#[test]
fn signatures() -> Result {
    let new = Signature::new("abcdefghijabcdefghijabcdefghijabcd")?.older(SHARED)?;
    let old = Signature::new(SHARED)?;
    let header = old.sign(b"POST /a", b"body");
    new.check(b"POST /a", b"body", &header)?;
    assert_eq!(code(new.check(b"POST /b", b"body", &header)), "wrong_signature");
    assert_eq!(code(new.check(b"POST /", b"abody", &header)), "wrong_signature");
    assert_eq!(
        code(old.check(b"POST /a", b"body", &new.sign(b"POST /a", b"body"))),
        "wrong_signature"
    );
    let time = header.split(',').next().unwrap();
    let later = header.replace(time, &format!("t={}", seconds() - 400));
    assert_eq!(code(new.check(b"POST /a", b"body", &later)), "old_signature");
    for bad in ["", "t=,v1=", "t=99999999999999999999", "v1=x", "t=-9223372036854775808,v1=x"] {
        assert_eq!(code(new.check(b"", b"", bad)), "old_signature", "{bad}");
    }
    Ok(())
}

#[tokio::test]
async fn pairing() -> Result {
    let pairing = Pairing::new(&Store::memory());
    let new = pairing.begin("TV").await?;
    let shown = new.code.show().to_uppercase();
    pairing.allow(5, &shown).await?;
    assert_eq!(code(pairing.allow(6, &shown).await), "unknown_code");
    assert_eq!(pairing.done(new.token.show()).await?.as_deref(), Some("5"));
    assert_eq!(code(pairing.done(new.token.show()).await), "old_code");
    Ok(())
}
