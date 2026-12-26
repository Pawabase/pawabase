//! Signing in with someone else's account, against a provider that says what the test wants.
mod common;
use axum::{body::Body, http::Request};
use common::*;
use kernel::testing::{Answer, Client};
use serde_json::{Value, json};

struct Trip {
    state: String,
    nonce: String,
    cookie: String,
    location: String,
}
async fn send(
    client: &Client,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: &str,
) -> Answer {
    let mut request = Request::builder().method(method).uri(path);
    for (name, value) in headers {
        request = request.header(*name, *value);
    }
    client
        .with("", None)
        .send(request.body(Body::from(body.to_owned())).unwrap())
        .await
}
fn query(url: &str, name: &str) -> String {
    url::Url::parse(url)
        .unwrap()
        .query_pairs()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.into_owned())
        .unwrap_or_default()
}
fn trip(answer: &Answer) -> Trip {
    assert_eq!(
        answer.status,
        303,
        "{}",
        String::from_utf8_lossy(&answer.body)
    );
    let location = answer.headers["location"].to_str().unwrap().to_owned();
    let cookie = answer.headers["set-cookie"].to_str().unwrap();
    assert!(cookie.contains("HttpOnly") && cookie.contains("SameSite=Lax"));
    Trip {
        state: query(&location, "state"),
        nonce: query(&location, "nonce"),
        cookie: cookie.split(';').next().unwrap().to_owned(),
        location,
    }
}
async fn leave(p: &Project, more: &str) -> Trip {
    trip(
        &send(
            &p.client,
            "GET",
            &format!(
                "/auth/v1/authorize/work?redirect_to=https%3A%2F%2Fapp.example.com%2Fin{more}"
            ),
            &[],
            "",
        )
        .await,
    )
}
async fn come_back(p: &Project, trip: &Trip) -> String {
    let answer = send(
        &p.client,
        "GET",
        &format!("/auth/v1/callback/work?code=c&state={}", trip.state),
        &[("cookie", &trip.cookie)],
        "",
    )
    .await;
    assert_eq!(
        answer.status,
        303,
        "{}",
        String::from_utf8_lossy(&answer.body)
    );
    answer.headers["location"].to_str().unwrap().to_owned()
}
/// What came after the `#`.
fn fragment(to: &str, name: &str) -> String {
    query(
        &format!("http://x/?{}", to.split_once('#').map_or("", |f| f.1)),
        name,
    )
}
async fn with_provider(name: &str, mail: bool) -> (Project, Idp) {
    let (p, idp) = (
        if mail {
            with_mail(name).await
        } else {
            quiet(name).await
        },
        Idp::start().await,
    );
    let saved = p
        .admin
        .ask(
            "PUT",
            "/auth/v1/manage/providers/work",
            json!({"client_id": "our-id", "client_secret": "our-secret", "issuer": idp.address}),
        )
        .await;
    assert_eq!(saved.status, 200, "{}", saved.json());
    assert!(!saved.json().to_string().contains("our-secret"));
    (p, idp)
}
async fn sign_in(p: &Project, idp: &Idp, subject: &str, email: &str, verified: bool) -> String {
    let t = leave(p, "").await;
    idp.say(subject, email, verified, &t.nonce);
    come_back(p, &t).await
}

#[tokio::test(flavor = "multi_thread")]
async fn there_and_back() {
    let (p, idp) = with_provider("auth_oauth", false).await;
    let t = leave(&p, "").await;
    assert!(
        t.location
            .starts_with(&format!("{}/authorize", idp.address))
            && query(&t.location, "code_challenge_method") == "S256"
    );
    idp.say("42", "Ada@example.com", true, &t.nonce);
    let to = come_back(&p, &t).await;
    assert!(to.starts_with("https://app.example.com/in#"), "{to}");
    let me = p
        .token(&json!({"access_token": fragment(&to, "access_token")}))
        .get("/auth/v1/user")
        .await
        .json();
    assert_eq!(
        (
            &me["email"],
            &me["email_verified"],
            &me["name"],
            &me["identities"][0]["provider"]
        ),
        (
            &json!("ada@example.com"),
            &json!(true),
            &json!("Ada"),
            &json!("work")
        )
    );
    let asked = idp.asked.lock().unwrap()[0].clone();
    assert_eq!(
        (
            asked["client_secret"].as_str(),
            asked["redirect_uri"].as_str()
        ),
        ("our-secret", "http://localhost:8000/auth/v1/callback/work")
    );
    use sha2::Digest;
    assert_eq!(
        b64(&sha2::Sha256::digest(asked["code_verifier"].as_bytes())),
        query(&t.location, "code_challenge")
    );
    // the same way back again leads nowhere
    assert_eq!(
        send(
            &p.client,
            "GET",
            &format!("/auth/v1/callback/work?code=c&state={}", t.state),
            &[("cookie", &t.cookie)],
            ""
        )
        .await
        .status,
        400
    );
    // the next time it is the same person, whatever address they have there now
    sign_in(&p, &idp, "42", "elsewhere@example.com", true).await;
    assert_eq!(p.count("SELECT count(*) FROM auth.users").await, 1);
    assert_eq!(
        p.count(
            "SELECT count(*) FROM auth.providers WHERE position('our-secret'::bytea in sealed) > 0"
        )
        .await,
        0
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn what_does_not_fit_is_refused() {
    let (p, idp) = with_provider("auth_oauth_bad", false).await;
    // another browser, or no trip at all
    let t = leave(&p, "").await;
    idp.say("42", "ada@example.com", true, &t.nonce);
    for cookie in ["", "x=y", &format!("{}x", t.cookie)] {
        assert_eq!(
            send(
                &p.client,
                "GET",
                &format!("/auth/v1/callback/work?code=c&state={}", t.state),
                &[("cookie", cookie)],
                ""
            )
            .await
            .status,
            400
        );
    }
    assert!(
        come_back(&p, &t).await.contains("access_token"),
        "a stranger's try used it up"
    );
    let now = chrono::Utc::now().timestamp();
    for (field, value) in [
        ("nonce", json!("another")),
        ("aud", json!("someone-else")),
        ("aud", json!(["our-id", "someone-else"])),
        ("iss", json!("https://evil.example")),
        ("exp", json!(now - 600)),
        ("azp", json!("someone-else")),
        ("sub", json!("")),
    ] {
        let t = leave(&p, "").await;
        let mut claims = idp.say("7", "eve@example.com", true, &t.nonce);
        claims[field] = value.clone();
        *idp.says.lock().unwrap() = claims;
        assert_eq!(
            fragment(&come_back(&p, &t).await, "error"),
            "provider_failed",
            "{field} {value}"
        );
    }
    assert_eq!(p.count("SELECT count(*) FROM auth.users").await, 1);
    assert_eq!(
        send(
            &p.client,
            "GET",
            "/auth/v1/authorize/work?redirect_to=https%3A%2F%2Fevil.example",
            &[],
            ""
        )
        .await
        .status,
        400
    );
    assert_eq!(
        send(&p.client, "GET", "/auth/v1/authorize/nothing", &[], "")
            .await
            .status,
        404
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn accounts_join_only_when_both_sides_are_sure() {
    let (p, idp) = with_provider("auth_oauth_join", true).await;
    let (session, _) = p.person("ada@example.com").await;
    // the provider does not say the address is theirs
    let new = sign_in(&p, &idp, "1", "nobody@example.com", false).await;
    assert_eq!(fragment(&new, "error"), "email_not_verified");
    assert_eq!(
        sign_in(&p, &idp, "2", "ada@example.com", false).await,
        new,
        "the answers tell who has an account"
    );
    assert_eq!(
        p.count("SELECT count(*) FROM auth.identities WHERE subject = '2'")
            .await,
        0
    );
    assert_eq!(
        fragment(
            &sign_in(&p, &idp, "1", "nobody@example.com", false).await,
            "error"
        ),
        "email_not_verified",
        "a second try goes round it"
    );
    // our account's address was never confirmed: someone may have put it there before its owner came
    p.admin
        .post(
            "/auth/v1/manage/users",
            json!({"email": "bob@example.com", "password": "a squatter's one"}),
        )
        .await;
    assert_eq!(
        fragment(
            &sign_in(&p, &idp, "3", "bob@example.com", true).await,
            "error"
        ),
        "email_not_verified"
    );
    assert_eq!(
        p.count("SELECT count(*) FROM auth.identities WHERE subject = '3'")
            .await,
        0
    );
    assert!(
        p.mail
            .next("bob@example.com")
            .await
            .contains("links/recovery")
    );
    // both are
    let to = sign_in(&p, &idp, "4", "ada@example.com", true).await;
    assert_eq!(
        p.token(&json!({"access_token": fragment(&to, "access_token")}))
            .get("/auth/v1/user")
            .await
            .json()["id"],
        session["user"]["id"]
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn adding_and_removing_a_provider() {
    let (p, idp) = with_provider("auth_oauth_link", false).await;
    let (_, ada) = p.person("ada@example.com").await;
    let start = async |who: &Client| {
        let url = who
            .post("/auth/v1/identities/link?provider=work", Value::Null)
            .await
            .json()["url"]
            .as_str()
            .unwrap()
            .to_owned();
        (
            query(&url, "link_token"),
            url.split("localhost:8000").nth(1).unwrap().to_owned(),
        )
    };
    let (token, page) = start(&ada).await;
    let shown = send(&p.client, "GET", &page, &[], "").await;
    assert!(
        shown.status == 200 && String::from_utf8_lossy(&shown.body).contains("ada@example.com"),
        "whose account it is has to be said"
    );
    let form = [("content-type", "application/x-www-form-urlencoded")];
    let press = async |origin: &str, token: &str| {
        send(
            &p.client,
            "POST",
            "/auth/v1/authorize/work",
            &[form[0], ("origin", origin)],
            &format!("link_token={token}"),
        )
        .await
    };
    assert_eq!(press("https://evil.example", &token).await.status, 403);
    let t = trip(&press("http://localhost:8000", &token).await);
    idp.say("9", "work@example.com", true, &t.nonce);
    assert_eq!(fragment(&come_back(&p, &t).await, "linked"), "work");
    assert_eq!(press("http://localhost:8000", &token).await.status, 400);
    // someone else cannot have the same one
    let (_, bob) = p.person("bob@example.com").await;
    let t = trip(&press("http://localhost:8000", &start(&bob).await.0).await);
    idp.say("9", "work@example.com", true, &t.nonce);
    assert_eq!(
        fragment(&come_back(&p, &t).await, "error"),
        "identity_already_linked"
    );
    // the last way in stays
    let id = ada.get("/auth/v1/user").await.json()["identities"][0]["id"]
        .as_i64()
        .unwrap();
    assert_eq!(
        bob.ask("DELETE", &format!("/auth/v1/identities/{id}"), Value::Null)
            .await
            .status,
        404
    );
    p.run("UPDATE auth.users SET password = NULL WHERE email = 'ada@example.com'")
        .await;
    assert_eq!(
        code(
            &ada.ask("DELETE", &format!("/auth/v1/identities/{id}"), Value::Null)
                .await
        ),
        "last_way_in"
    );
    p.run("UPDATE auth.users SET password = 'x' WHERE email = 'ada@example.com'")
        .await;
    assert_eq!(
        ada.ask("DELETE", &format!("/auth/v1/identities/{id}"), Value::Null)
            .await
            .status,
        204
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_code_instead_of_tokens() {
    let (p, idp) = with_provider("auth_oauth_code", false).await;
    use sha2::Digest;
    let verifier = "v".repeat(50);
    let challenge = b64(&sha2::Sha256::digest(verifier.as_bytes()));
    let get_code = async || {
        let t = leave(
            &p,
            &format!("&code_challenge={challenge}&code_challenge_method=S256"),
        )
        .await;
        idp.say("42", "ada@example.com", true, &t.nonce);
        let to = come_back(&p, &t).await;
        assert!(!to.contains("access_token"));
        query(&to, "code")
    };
    let trade = async |body: Value| p.client.post("/auth/v1/token/exchange", body).await;
    assert_eq!(
        trade(json!({"code": get_code().await})).await.status,
        400,
        "without the verifier"
    );
    let once = get_code().await;
    assert_eq!(
        trade(json!({"code": once, "code_verifier": "wrong"}))
            .await
            .status,
        400
    );
    assert_eq!(
        trade(json!({"code": once, "code_verifier": verifier}))
            .await
            .status,
        400,
        "a code that was tried wrongly is gone"
    );
    let good = get_code().await;
    assert_eq!(
        trade(json!({"code": good, "code_verifier": verifier}))
            .await
            .json()["user"]["email"],
        "ada@example.com"
    );
    assert_eq!(
        trade(json!({"code": good, "code_verifier": verifier}))
            .await
            .status,
        400
    );
}
