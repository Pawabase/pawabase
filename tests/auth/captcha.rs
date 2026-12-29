//! Bot protection: our own puzzle, the providers', blocking, and passes for the app's forms.
use crate::common::*;
use ax1s_http::{Axis, options, post};
use pawabase::engine::testing::Client;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

/// Solves a puzzle as a browser does.
fn solve(check: &Value) -> String {
    let (salt, bits) = (check["salt"].as_str().unwrap(), check["bits"].as_u64().unwrap());
    assert!(salt.len() < 40, "the browser's solver takes one block");
    let number = (0u64..)
        .find(|number| {
            let hash = Sha256::digest(format!("{salt}:{number}"));
            u64::from_be_bytes(hash[..8].try_into().unwrap()).leading_zeros() as u64 >= bits
        })
        .unwrap();
    format!("pow1.{}.{number}", check["challenge"].as_str().unwrap())
}

fn sign_up(name: &str) -> Value {
    json!({"email": format!("{name}@example.com"), "password": PASSWORD})
}

/// Like a browser of its own.
fn browser(p: &Project) -> Client {
    p.client.header("user-agent", "Mozilla/5.0 Chrome/130 Safari/537")
}

#[tokio::test(flavor = "multi_thread")]
async fn everyone_solves_a_puzzle() {
    let p = quiet("auth_captcha_always").await;
    let person = browser(&p);
    assert_eq!(person.post("/auth/v1/signup", sign_up("before")).await.status, 201);
    p.set(json!({"captcha": {"mode": "always", "difficulty": 10}})).await;
    let shown = person.get("/auth/v1/settings").await.json();
    assert_eq!(shown["captcha"]["actions"]["signup"], "always");

    let asked = person.post("/auth/v1/signup", sign_up("ada")).await;
    assert_eq!((asked.status.as_u16(), code(&asked).as_str()), (403, "captcha_required"));
    let answer = solve(&asked.json()["details"]["captcha"]);
    // not for another action, and not changed
    let wrong = person.header("x-captcha-token", &answer);
    assert_eq!(code(&wrong.post("/auth/v1/magic-link", sign_up("ada")).await), "captcha_failed");
    let changed = person.header("x-captcha-token", &answer.replace("pow1.", "pow1.x"));
    assert_eq!(code(&changed.post("/auth/v1/signup", sign_up("ada")).await), "captcha_failed");
    let right = person.header("x-captcha-token", &answer);
    let made = right.post("/auth/v1/signup", sign_up("ada")).await;
    assert_eq!(made.status, 201, "{}", made.json());
    let again = person.header("x-captcha-token", &answer);
    assert_eq!(code(&again.post("/auth/v1/signup", sign_up("eve")).await), "captcha_failed");

    // it spares this browser the next one, and no other
    let clearance = made.headers["x-captcha-clearance"].to_str().unwrap();
    let cleared = person.header("x-captcha-clearance", clearance);
    let session = cleared.post("/auth/v1/token", sign_up("ada")).await;
    assert_eq!(session.status, 200, "{}", session.json());
    let other = p.client.header("user-agent", "curl/8").header("x-captcha-clearance", clearance);
    assert_eq!(code(&other.post("/auth/v1/token", sign_up("ada")).await), "captcha_required");

    // a session goes on without, and servers are never asked
    let refresh =
        json!({"grant_type": "refresh_token", "refresh_token": session.json()["refresh_token"]});
    assert_eq!(person.post("/auth/v1/token", refresh).await.status, 200);
    assert_eq!(p.admin.post("/auth/v1/token", sign_up("ada")).await.status, 200);
    p.set(json!({"captcha": {"actions": {"signin": "off"}}})).await;
    assert_eq!(person.post("/auth/v1/token", sign_up("ada")).await.status, 200);
    p.set(json!({"captcha": {"actions": {"signin": null}, "trusted_ips": ["203.0.113.0/24"]}}))
        .await;
    assert_eq!(person.post("/auth/v1/token", sign_up("ada")).await.status, 200);

    let seen = p.admin.get("/auth/v1/manage/captcha").await.json();
    assert_eq!(seen["stats"]["by_action"]["signup"]["passed"], 1, "{seen}");
    assert_eq!(seen["stats"]["totals"]["cleared"], 1);
    assert_eq!(seen["recent"][0]["method"], "signup");
}

#[tokio::test(flavor = "multi_thread")]
async fn only_an_attack_is_asked_and_then_blocked() {
    let p = quiet("auth_captcha_adaptive").await;
    p.person("ada@example.com").await;
    p.set(json!({"captcha": {"mode": "adaptive", "difficulty": 10}, "lockout": {"attempts": 100}}))
        .await;
    let person = browser(&p);
    let guess = json!({"email": "ada@example.com", "password": "a wrong guess"});
    let mut codes = vec![];
    for _ in 0..25 {
        codes.push(code(&person.post("/auth/v1/token", guess.clone()).await));
    }
    assert_eq!(codes[0], "invalid_credentials");
    assert_eq!(codes[5], "invalid_credentials", "a person mistypes too");
    let asked = codes.iter().position(|code| code == "captcha_required").expect("asked");
    assert!(asked > 5, "{codes:?}");
    // with a check each time, and still guessing
    for name in 0..12 {
        let guess = json!({"email": format!("{name}@example.com"), "password": "a wrong guess"});
        let refused = person.post("/auth/v1/token", guess.clone()).await;
        if code(&refused) != "captcha_required" {
            break;
        }
        let token = solve(&refused.json()["details"]["captcha"]);
        person.header("x-captcha-token", &token).post("/auth/v1/token", guess).await;
    }
    let blocked = person.post("/auth/v1/token", guess.clone()).await;
    assert_eq!((blocked.status.as_u16(), code(&blocked).as_str()), (429, "too_many_attempts"));
    assert!(blocked.headers.contains_key("retry-after"));
    // someone else is not
    let mut other = person.clone();
    other.ip = "198.51.100.9".into();
    assert_eq!(
        other
            .post("/auth/v1/token", json!({"email": "ada@example.com", "password": PASSWORD}))
            .await
            .status,
        200
    );
    assert_eq!(other.post("/auth/v1/signup", sign_up("bob")).await.status, 201);

    let seen = p.admin.get("/auth/v1/manage/captcha").await.json();
    assert_eq!(seen["blocked"][0]["address"], "203.0.113.7");
    assert!(
        seen["recent"]
            .as_array()
            .unwrap()
            .iter()
            .any(|line| line["reason"].as_str().unwrap().starts_with("blocked"))
    );
    let gone =
        p.admin.ask("DELETE", "/auth/v1/manage/captcha/blocks/203.0.113.7", Value::Null).await;
    assert_eq!(gone.status, 204);
    assert_eq!(person.post("/auth/v1/signup", sign_up("eve")).await.status, 201);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_pass_for_a_form() {
    let p = quiet("auth_captcha_forms").await;
    let page = browser(&p).header("origin", "https://shop.example.com");
    let script = p.client.with("", None).get("/auth/v1/captcha/widget.js").await;
    assert_eq!(script.status, 200);
    assert!(script.body.len() > 10_000);
    // also while signing in is not guarded
    let earn = async |action: &str| {
        let asked = page.post("/auth/v1/captcha/challenge", json!({"action": action})).await.json();
        assert_eq!(asked["required"], true, "{asked}");
        let token = solve(&asked["captcha"]);
        page.post("/auth/v1/captcha/redeem", json!({"action": action, "token": token})).await
    };
    p.set(json!({"captcha": {"difficulty": 10}})).await;
    let earned = earn("contact").await.json();
    let pass = earned["pass"].as_str().unwrap();
    let ask = json!({"response": pass, "action": "contact", "remoteip": "203.0.113.7"});
    let verify = "/auth/v1/captcha/siteverify";
    assert_eq!(code(&page.post(verify, ask.clone()).await), "secret_key_needed");
    let other = p.admin.post(verify, json!({"response": pass, "action": "order"})).await.json();
    assert_eq!(other["error-codes"][0], "action-mismatch");
    let good = p.admin.post(verify, ask.clone()).await.json();
    assert_eq!((&good["success"], &good["hostname"]), (&json!(true), &json!("shop.example.com")));
    assert_eq!((&good["same_address"], &good["score"]), (&json!(true), &json!(1.0)));
    assert_eq!(p.admin.post(verify, ask).await.json()["error-codes"][0], "timeout-or-duplicate");
    // as a form, the way Turnstile's libraries send it
    let pass = earn("contact").await.json()["pass"].as_str().unwrap().to_owned();
    let request = http::Request::post(verify)
        .header("content-type", "application/x-www-form-urlencoded")
        .body(ax1s_http::Body::from(format!("secret=x&response={pass}")))
        .unwrap();
    assert_eq!(p.admin.send(request).await.json()["success"], true);

    // a pass for signing in is taken there, and only our own sites get one
    p.set(json!({"captcha": {"mode": "always"}})).await;
    let pass = earn("signup").await.json()["pass"].as_str().unwrap().to_owned();
    let made = page.header("x-captcha-token", &pass).post("/auth/v1/signup", sign_up("ada")).await;
    assert_eq!(made.status, 201, "{}", made.json());
    p.set(json!({"captcha": {"hostnames": ["*.example.org"]}})).await;
    assert_eq!(code(&earn("contact").await), "captcha_failed");
    let named = page.post("/auth/v1/captcha/challenge", json!({"action": "Not A Name"})).await;
    assert_eq!(named.status, 422);
}

/// Stands for Turnstile: a token says what is answered.
#[post("/verify")]
async fn verify(body: bytes::Bytes) -> Result<String, ax1s_http::Status> {
    let body = String::from_utf8(body.to_vec()).unwrap();
    let has = |part: &str| body.contains(part);
    if has("response=down") {
        return Err(ax1s_http::Status::BAD_GATEWAY);
    }
    Ok(if !has("secret=the-secret") {
        json!({"success": false, "error-codes": ["invalid-input-secret"]})
    } else if has("response=good") {
        json!({"success": true, "hostname": "example.com", "action": "signup"})
    } else {
        json!({"success": false, "error-codes": ["invalid-input-response"]})
    }
    .to_string())
}

#[tokio::test(flavor = "multi_thread")]
async fn somebody_elses_check() {
    let door = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = door.local_addr().unwrap().port();
    drop(door);
    tokio::spawn(Axis::new(options! { routes: [verify] }).listen(("127.0.0.1", port)));
    let p = quiet_with("auth_captcha_hosted", |s| {
        s.captcha_verify_url = Some(format!("http://127.0.0.1:{port}/verify"));
    })
    .await;
    let settings = "/auth/v1/manage/settings";
    let change = json!({"captcha": {"mode": "always", "provider": "turnstile", "difficulty": 10}});
    assert_eq!(p.admin.ask("PATCH", settings, change.clone()).await.status, 422, "without keys");
    p.set(json!({"captcha": {"site_key": "site", "secret_key": "the-secret"}})).await;
    p.set(change).await;
    // the secret is nowhere to be read
    let kept = p.admin.get(settings).await.json();
    assert_eq!(kept["captcha"]["has_secret"], true);
    assert!(kept["captcha"].get("sealed_key").is_none());
    assert_eq!(
        p.count("SELECT count(*) FROM pb.audit WHERE details::text LIKE '%the-secret%'").await,
        0
    );
    assert_eq!(
        p.count("SELECT count(*) FROM auth.settings WHERE value::text LIKE '%the-secret%'").await,
        0
    );
    assert_eq!(p.admin.get("/auth/v1/manage/captcha/keys").await.json()["ok"], true);

    let person = browser(&p);
    let with = |token: &str| person.header("x-captcha-token", token);
    let asked = person.post("/auth/v1/signup", sign_up("ada")).await.json();
    assert_eq!(asked["details"]["captcha"]["site_key"], "site");
    assert_eq!(with("good-1").post("/auth/v1/signup", sign_up("ada")).await.status, 201);
    assert_eq!(code(&with("good-1").post("/auth/v1/signup", sign_up("b")).await), "captcha_failed");
    assert_eq!(code(&with("bad").post("/auth/v1/signup", sign_up("b")).await), "captcha_failed");
    // away: our own puzzle instead, or everyone, or nobody
    let instead = with("down-1").post("/auth/v1/signup", sign_up("bob")).await;
    assert_eq!(code(&instead), "captcha_required");
    let answer = solve(&instead.json()["details"]["captcha"]);
    assert_eq!(with(&answer).post("/auth/v1/signup", sign_up("bob")).await.status, 201);
    p.set(json!({"captcha": {"fail_mode": "closed", "block_score": 101}})).await;
    assert_eq!(person.post("/auth/v1/signup", sign_up("cy")).await.status, 503);
    p.set(json!({"captcha": {"fail_mode": "open"}})).await;
    assert_eq!(person.post("/auth/v1/signup", sign_up("cy")).await.status, 201);
}
