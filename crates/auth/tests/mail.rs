//! What goes through someone's mail: it works once, for them, and nobody else learns anything from it.
mod common;
use common::*;
use kernel::testing::Client;
use serde_json::{Value, json};
use std::time::Duration;

const TO: &str = "https://app.example.com/welcome";

#[tokio::test(flavor = "multi_thread")]
async fn signing_up_says_nothing_about_who_is_here() {
    let p = with_mail("auth_mail_signup").await;
    p.person("known@example.com").await;
    let sign_up = async |email: &str| {
        p.client.post("/auth/v1/signup", json!({"email": email, "password": "another password", "name": "A", "redirect_to": TO})).await
    };
    let shape = |mut answer: Value| {
        for field in ["id", "email", "username", "created_at"] {
            assert!(answer["user"][field].is_string());
            answer["user"][field] = json!("");
        }
        answer
    };
    let (new, known) = (
        sign_up("new@example.com").await,
        sign_up("known@example.com").await,
    );
    assert_eq!(
        (new.status, shape(new.json())),
        (known.status, shape(known.json()))
    );
    assert_eq!(new.json()["session"], Value::Null);
    assert!(
        p.mail
            .next("known@example.com")
            .await
            .contains("already has an account")
    );
    // nobody is made before the address is confirmed
    assert_eq!(p.count("SELECT count(*) FROM auth.users").await, 1);
    assert_eq!(
        code(&p.sign_in("new@example.com", "another password").await),
        "invalid_credentials"
    );
    let token = link_token(&p.mail.next("new@example.com").await);
    assert_eq!(
        p.count(&format!(
            "SELECT count(*) FROM auth.codes WHERE hash = '{token}'"
        ))
        .await
            + p.count(&format!(
                "SELECT count(*) FROM pb.jobs WHERE payload::text LIKE '%{token}%'"
            ))
            .await,
        0,
        "a token is kept as it is"
    );
    // the same link pressed many times at once makes one account and one session
    let answers = futures::future::join_all(
        (0..6).map(|_| p.client.post("/auth/v1/verify", json!({"token": token}))),
    )
    .await;
    let good: Vec<_> = answers.iter().filter(|a| a.status == 200).collect();
    assert_eq!(good.len(), 1);
    assert_eq!(good[0].json()["user"]["id"], new.json()["user"]["id"]);
    assert_eq!(
        p.sign_in("new@example.com", "another password")
            .await
            .status,
        200
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn asking_for_mail_is_answered_alike() {
    let p = with_mail("auth_mail_alike").await;
    p.set(json!({"methods": {"email_code": true}})).await;
    p.person("known@example.com").await;
    for path in ["recover", "magic-link", "email-code", "verify/request"] {
        let ask = async |email: &str| {
            let a = p
                .client
                .post(
                    &format!("/auth/v1/{path}"),
                    json!({"email": email, "create_user": false}),
                )
                .await;
            (a.status, a.json())
        };
        let known = ask("known@example.com").await;
        assert_eq!(
            (known.0.as_u16(), &known),
            (200, &ask("nobody@example.com").await),
            "{path}"
        );
    }
    p.mail.next("known@example.com").await;
    assert!(
        p.mail
            .wait("nobody@example.com", Duration::from_secs(2))
            .await
            .is_none()
    );
    // tokens only go to addresses the project named
    let mut elsewhere = p.client.clone();
    elsewhere.ip = "198.51.100.4".into();
    for to in [
        "https://evil.example",
        "https://app.example.com.evil.example/",
        "https://app.example.com@evil.example/",
        "javascript:alert(1)",
        "//evil.example",
        "http://app.example.com/",
        "https://other.example.com/inside",
        "https://other.example.com/in/../out",
    ] {
        assert_eq!(
            code(
                &elsewhere
                    .post(
                        "/auth/v1/magic-link",
                        json!({"email": "known@example.com", "redirect_to": to})
                    )
                    .await
            ),
            "redirect_not_allowed",
            "{to}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_new_password_ends_everything_else() {
    let p = with_mail("auth_mail_recover").await;
    let (_, ada) = p.person("ada@example.com").await;
    for _ in 0..2 {
        p.client
            .post("/auth/v1/recover", json!({"email": "ada@example.com"}))
            .await;
    }
    let (one, two) = (
        link_token(&p.mail.next("ada@example.com").await),
        link_token(&p.mail.next("ada@example.com").await),
    );
    let set = async |token: &str, password: &str| {
        p.client
            .post(
                "/auth/v1/recover/confirm",
                json!({"token": token, "password": password}),
            )
            .await
    };
    assert_eq!(code(&set(&one, "short").await), "weak_password");
    assert_eq!(set(&one, "a brand new one").await.status, 200);
    assert_eq!(ada.get("/auth/v1/user").await.status, 401);
    assert_eq!(
        code(&set(&two, "a second new one").await),
        "invalid_code",
        "the other link still works"
    );
    assert_eq!(
        p.sign_in("ada@example.com", "a brand new one").await.status,
        200
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn codes_take_five_tries() {
    let p = with_mail("auth_mail_code").await;
    p.set(json!({"methods": {"email_code": true}})).await;
    let try_code = async |code: &str| {
        p.client
            .post(
                "/auth/v1/email-code/verify",
                json!({"email": "ada@example.com", "code": code}),
            )
            .await
    };
    p.client
        .post("/auth/v1/email-code", json!({"email": "ada@example.com"}))
        .await;
    let right = digits(&p.mail.next("ada@example.com").await);
    let wrong = if right == "000000" {
        "000001"
    } else {
        "000000"
    };
    assert_eq!(
        futures::future::join_all((0..5).map(|_| try_code(wrong)))
            .await
            .iter()
            .filter(|a| a.status == 400)
            .count(),
        5
    );
    assert_eq!(try_code(&right).await.status, 400, "a sixth try");
    p.client
        .post("/auth/v1/email-code", json!({"email": "ada@example.com"}))
        .await;
    let right = digits(&p.mail.next("ada@example.com").await);
    let answers = futures::future::join_all((0..4).map(|_| try_code(&right))).await;
    assert_eq!(answers.iter().filter(|a| a.status == 200).count(), 1);
    assert_eq!(
        p.count("SELECT count(*) FROM auth.users WHERE email_verified_at IS NOT NULL")
            .await,
        1
    );
}

async fn press(client: &Client, path: &str, form: &str) -> kernel::testing::Answer {
    client
        .with("", None)
        .send(
            axum::http::Request::post(path)
                .header("content-type", "application/x-www-form-urlencoded")
                .body(form.to_owned().into())
                .unwrap(),
        )
        .await
}
#[tokio::test(flavor = "multi_thread")]
async fn links_act_when_pressed_not_when_opened() {
    let p = with_mail("auth_mail_link").await;
    p.client
        .post(
            "/auth/v1/magic-link",
            json!({"email": "ada@example.com", "redirect_to": TO}),
        )
        .await;
    let mail = p.mail.next("ada@example.com").await;
    let (token, path) = (
        link_token(&mail),
        mail.split("http://localhost:8000")
            .nth(1)
            .unwrap()
            .split_whitespace()
            .next()
            .unwrap()
            .to_owned(),
    );
    for _ in 0..2 {
        assert_eq!(p.client.with("", None).get(&path).await.status, 200);
    }
    assert_eq!(p.count("SELECT count(*) FROM auth.users").await, 0);
    let there = press(
        &p.client,
        "/auth/v1/links/magic",
        &format!("token={token}&redirect_to=https%3A%2F%2Fapp.example.com%2Fwelcome"),
    )
    .await;
    let to = there.headers["location"].to_str().unwrap().to_owned();
    assert!(
        there.status == 303 && to.starts_with(&format!("{TO}#access_token=")),
        "{to}"
    );
    assert_eq!(
        press(&p.client, "/auth/v1/links/magic", &format!("token={token}"))
            .await
            .status,
        400
    );
    // nothing sent along becomes part of the page
    let page = p
        .client
        .with("", None)
        .get("/auth/v1/links/magic?token=%22%3E%3Cscript%3Ealert(1)%3C/script%3E")
        .await;
    assert!(!String::from_utf8_lossy(&page.body).contains("<script"));
}

/// Someone signs up with an address that is not theirs, and waits for its owner.
#[tokio::test(flavor = "multi_thread")]
async fn an_unconfirmed_account_gives_its_maker_nothing() {
    let p = with_mail("auth_mail_squat").await;
    p.set(json!({"email_verification_required": false})).await;
    let squatter = p
        .client
        .post(
            "/auth/v1/signup",
            json!({"email": "victim@example.com", "password": "the squatter's one"}),
        )
        .await
        .json();
    p.mail.next("victim@example.com").await;
    p.run(&format!("INSERT INTO auth.identities (user_id, provider, subject) VALUES ('{}', 'google', 'squatter')", squatter["user"]["id"].as_str().unwrap())).await;
    p.client
        .post(
            "/auth/v1/magic-link",
            json!({"email": "victim@example.com"}),
        )
        .await;
    let owner = p
        .client
        .post(
            "/auth/v1/magic-link/verify",
            json!({"token": link_token(&p.mail.next("victim@example.com").await)}),
        )
        .await;
    assert_eq!(owner.status, 200, "{}", owner.json());
    assert_eq!(p.token(&squatter).get("/auth/v1/user").await.status, 401);
    assert_eq!(p.refresh(&squatter["refresh_token"]).await.status, 401);
    assert_eq!(
        p.sign_in("victim@example.com", "the squatter's one")
            .await
            .status,
        400
    );
    assert_eq!(p.count("SELECT count(*) FROM auth.identities").await, 0);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_new_address_is_confirmed_first() {
    let p = with_mail("auth_mail_change").await;
    let (_, ada) = p.person("ada@example.com").await;
    p.person("bob@example.com").await;
    let change = async |email: &str| {
        let a = ada
            .ask(
                "PATCH",
                "/auth/v1/user",
                json!({"email": email, "current_password": PASSWORD}),
            )
            .await;
        assert_eq!(a.status, 200);
        assert_eq!(a.json()["email"], "ada@example.com");
    };
    // a token someone copied is not enough to take the account
    for (body, code) in [
        (
            json!({"email": "thief@example.com"}),
            "current_password_needed",
        ),
        (
            json!({"email": "thief@example.com", "current_password": "a guess"}),
            "wrong_password",
        ),
    ] {
        let a = ada.ask("PATCH", "/auth/v1/user", body).await;
        assert_eq!(
            (a.status.as_u16(), common::code(&a)),
            (400, code.to_owned())
        );
    }
    change("bob@example.com").await;
    assert!(
        p.mail
            .wait("bob@example.com", Duration::from_secs(2))
            .await
            .is_none(),
        "it may not say who has an account, nor write to them"
    );
    change("new@example.com").await;
    assert_eq!(
        p.client
            .post(
                "/auth/v1/email/confirm",
                json!({"token": link_token(&p.mail.next("new@example.com").await)})
            )
            .await
            .json()["email"],
        "new@example.com"
    );
    let told = p.mail.next("ada@example.com").await;
    assert!(
        told.contains("ada@example.com") && !told.contains("token="),
        "{told}"
    );
    assert_eq!(p.sign_in("new@example.com", PASSWORD).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn admins_write_the_mails() {
    let p = with_mail("auth_mail_templates").await;
    let save = async |body: Value| {
        p.admin
            .ask("PUT", "/auth/v1/manage/templates/magic", body)
            .await
    };
    assert_eq!(
        save(json!({"subject": "Hi", "text": "no link here", "html": ""}))
            .await
            .status,
        422
    );
    assert_eq!(
        save(json!({"subject": "Hi", "text": "{{link}} {{password}}", "html": ""}))
            .await
            .status,
        422
    );
    assert_eq!(
        save(json!({"subject": "Hi", "text": "Go: {{link}}", "html": ""}))
            .await
            .json()["changed"],
        true
    );
    p.client
        .post("/auth/v1/magic-link", json!({"email": "ada@example.com"}))
        .await;
    assert!(p.mail.next("ada@example.com").await.starts_with("Go: http"));
    assert_eq!(
        p.admin
            .post(
                "/auth/v1/manage/email/test",
                json!({"to": "me@example.com"})
            )
            .await
            .json()["sent"],
        true
    );
    p.mail.next("me@example.com").await;
    // another part's mail
    kernel::jobs::Jobs::enqueue(
        &p.app.db().await.unwrap(),
        &kernel::jobs::NewJob::new(
            "mail",
            "you@example.com",
            json!({"subject": "S", "text": "from a function"}),
        ),
    )
    .await
    .unwrap();
    p.app.jobs.wake();
    assert!(
        p.mail
            .next("you@example.com")
            .await
            .contains("from a function")
    );
}
