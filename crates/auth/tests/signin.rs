//! Passwords, sessions, and what nobody may find out or do.
mod common;
use common::*;
use kernel::testing::PUBLISHABLE;
use serde_json::json;

#[tokio::test(flavor = "multi_thread")]
async fn a_whole_life() {
    let p = quiet("auth_life").await;
    let made = p.client.post("/auth/v1/signup", json!({"email": "Ada@Example.com", "password": PASSWORD, "name": "Ada", "data": {"team": "a"}})).await;
    assert_eq!(made.status, 201, "{}", made.json());
    let session = made.json();
    assert_eq!(session["user"]["email"], "ada@example.com");
    assert_eq!(p.sign_in("ADA@example.com", PASSWORD).await.status, 200);
    let ada = p.token(&session);
    let me = ada.get("/auth/v1/user").await.json();
    assert_eq!(
        (
            me["name"].as_str(),
            me["aal"].as_str(),
            me["user_metadata"]["team"].as_str()
        ),
        (Some("Ada"), Some("aal1"), Some("a"))
    );
    assert_eq!(
        ada.get("/auth/v1/sessions").await.json()["data"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        ada.get("/auth/v1/history").await.json()["data"][0]["kind"],
        "sign_in"
    );
    assert_eq!(
        p.client
            .with("", None)
            .get("/auth/v1/token-keys/jwks")
            .await
            .json()["keys"][0]["alg"],
        "EdDSA"
    );
    assert_eq!(
        p.client.with("", None).get("/auth/v1/user").await.status,
        401
    );

    // a new password ends the other sessions, and needs the old one
    assert_eq!(
        code(
            &ada.ask(
                "PATCH",
                "/auth/v1/user",
                json!({"password": "another good one", "current_password": "wrong"})
            )
            .await
        ),
        "wrong_password"
    );
    let other = p.token(&p.sign_in("ada@example.com", PASSWORD).await.json());
    assert_eq!(
        ada.ask(
            "PATCH",
            "/auth/v1/user",
            json!({"password": "another good one", "current_password": PASSWORD, "name": "Ada L"})
        )
        .await
        .json()["name"],
        "Ada L"
    );
    assert_eq!(other.get("/auth/v1/user").await.status, 401);
    assert_eq!(p.sign_in("ada@example.com", PASSWORD).await.status, 400);

    // signing out ends the token at once, not when it runs out
    assert_eq!(
        ada.post("/auth/v1/logout", json!({"scope": "local"}))
            .await
            .status,
        200
    );
    assert_eq!(code(&ada.get("/auth/v1/user").await), "session_ended");
    assert_eq!(p.refresh(&session["refresh_token"]).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn refresh_tokens_work_once() {
    let p = quiet("auth_refresh").await;
    let (first, _) = p.person("ada@example.com").await;
    // many at once get the same next one
    let answers =
        futures::future::join_all((0..8).map(|_| p.refresh(&first["refresh_token"]))).await;
    for answer in &answers {
        assert_eq!(answer.status, 200, "{}", answer.json());
    }
    let next = answers[0].json()["refresh_token"].clone();
    assert!(
        next != first["refresh_token"] && answers.iter().all(|a| a.json()["refresh_token"] == next)
    );
    let second = p.refresh(&next).await.json();
    assert_eq!(p.token(&second).get("/auth/v1/user").await.status, 200);
    // the first one again, later: someone copied it
    p.run("UPDATE auth.refresh_tokens SET used_at = now() - interval '1 minute' WHERE used_at IS NOT NULL").await;
    assert_eq!(
        code(&p.refresh(&first["refresh_token"]).await),
        "refresh_token_reused"
    );
    assert_eq!(p.refresh(&second["refresh_token"]).await.status, 401);
    assert_eq!(p.token(&second).get("/auth/v1/user").await.status, 401);
    assert_eq!(
        p.count("SELECT count(*) FROM auth.refresh_tokens WHERE length(hash) <> 64")
            .await,
        0
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn an_account_cannot_be_guessed_or_found() {
    let p = quiet("auth_guess").await;
    p.set(json!({"lockout": {"attempts": 4}})).await;
    p.person("ada@example.com").await;
    p.admin
        .post(
            "/auth/v1/manage/users",
            json!({"email": "nopass@example.com", "email_verified": true}),
        )
        .await;
    // no such account, a wrong password and an account without one: all the same, and as slow
    let mut answers = vec![];
    for email in [
        "ada@example.com",
        "nobody@example.com",
        "nopass@example.com",
    ] {
        let started = std::time::Instant::now();
        let answer = p.sign_in(email, "not the password").await;
        answers.push((answer.status, answer.json(), started.elapsed()));
    }
    assert!(
        answers.iter().all(|a| a.0 == 400 && a.1 == answers[0].1),
        "{answers:?}"
    );
    assert!(
        answers.iter().all(|a| a.2.as_millis() >= 5),
        "a password was not checked: {answers:?}"
    );
    // and both lock
    for email in ["ada@example.com", "nobody@example.com"] {
        for _ in 0..3 {
            p.sign_in(email, "not the password").await;
        }
        assert_eq!(code(&p.sign_in(email, PASSWORD).await), "locked_out");
    }
    // one address cannot ask for ever either
    let mut busy = p.client.clone();
    busy.ip = "198.51.100.9".into();
    let mut last = 0;
    for i in 0..31 {
        last = busy
            .post(
                "/auth/v1/token",
                json!({"email": format!("p{i}@example.com"), "password": "x"}),
            )
            .await
            .status
            .as_u16();
    }
    assert_eq!(last, 429);
}

#[tokio::test(flavor = "multi_thread")]
async fn nobody_promotes_themselves() {
    let p = quiet("auth_promote").await;
    p.admin
        .post(
            "/auth/v1/manage/roles",
            json!({"key": "boss", "permissions": ["everything"]}),
        )
        .await;
    let made = p.client.post("/auth/v1/signup", json!({"email": "eve@example.com", "password": PASSWORD, "roles": ["boss"], "app_metadata": {"plan": "gold"}, "email_verified": true, "data": {"roles": ["boss"]}})).await;
    assert_eq!(made.status, 201);
    let eve = p.token(&made.json());
    let me = eve.ask("PATCH", "/auth/v1/user", json!({"roles": ["boss"], "app_metadata": {"plan": "gold"}, "email_verified": true, "blocked": false})).await.json();
    assert_eq!(
        (&me["roles"], &me["app_metadata"], &me["email_verified"]),
        (&json!([]), &json!({}), &json!(false))
    );
    // nor do they reach what admins do
    let id = me["id"].as_str().unwrap();
    for (method, path) in [
        ("GET", "/auth/v1/manage/users"),
        ("PATCH", &format!("/auth/v1/manage/users/{id}")),
        ("PATCH", "/auth/v1/manage/settings"),
        ("GET", "/auth/v1/manage/admins"),
        ("POST", "/auth/v1/manage/roles"),
        ("GET", "/auth/v1/manage/providers"),
        ("GET", "/auth/v1/manage/history"),
        ("GET", "/auth/v1/manage/orgs"),
        ("POST", "/auth/v1/studio/refresh"),
    ] {
        for client in [&eve, &p.client, &p.client.with("", None)] {
            assert!(
                matches!(
                    client.ask(method, path, json!({})).await.status.as_u16(),
                    401 | 403
                ),
                "{method} {path}"
            );
        }
    }
    // an admin's change shows in the next token
    assert_eq!(
        p.admin
            .ask(
                "PATCH",
                &format!("/auth/v1/manage/users/{id}"),
                json!({"roles": ["boss"], "app_metadata": {"plan": "gold"}})
            )
            .await
            .status,
        200
    );
    let next = p.refresh(&made.json()["refresh_token"]).await.json();
    let caller = p
        .app
        .keys()
        .caller(next["access_token"].as_str().unwrap())
        .unwrap();
    assert_eq!(
        (caller.roles, caller.permissions),
        (vec!["boss".to_owned()], vec!["everything".to_owned()])
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn blocked_is_out_now() {
    let p = quiet("auth_block").await;
    let (session, ada) = p.person("ada@example.com").await;
    let id = session["user"]["id"].as_str().unwrap();
    assert_eq!(
        p.admin
            .ask(
                "PATCH",
                &format!("/auth/v1/manage/users/{id}"),
                json!({"blocked": true})
            )
            .await
            .json()["blocked"],
        true
    );
    assert_eq!(ada.get("/auth/v1/user").await.status, 401);
    assert_eq!(p.refresh(&session["refresh_token"]).await.status, 401);
    assert_eq!(
        code(&p.sign_in("ada@example.com", PASSWORD).await),
        "account_blocked"
    );
    assert_eq!(
        p.admin
            .ask(
                "DELETE",
                &format!("/auth/v1/manage/users/{id}"),
                json!(null)
            )
            .await
            .status,
        204
    );
    assert_eq!(p.count("SELECT count(*) FROM auth.sessions").await, 0);
    assert_eq!(
        p.count("SELECT count(*) FROM pb.audit WHERE target <> ''")
            .await,
        3
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn guests_become_people_once() {
    let p = quiet("auth_guest").await;
    assert_eq!(
        code(&p.client.post("/auth/v1/anonymous", json!({})).await),
        "anonymous_disabled"
    );
    p.set(json!({"methods": {"anonymous": true}})).await;
    let session = p.client.post("/auth/v1/anonymous", json!({})).await.json();
    let guest = p.token(&session);
    assert_eq!(session["user"]["is_anonymous"], true);
    p.person("taken@example.com").await;
    assert_eq!(
        code(
            &guest
                .post(
                    "/auth/v1/anonymous/upgrade",
                    json!({"email": "taken@example.com", "password": PASSWORD})
                )
                .await
        ),
        "email_taken"
    );
    let user = guest
        .post(
            "/auth/v1/anonymous/upgrade",
            json!({"email": "ada@example.com", "password": PASSWORD}),
        )
        .await;
    assert_eq!(
        (
            user.status.as_u16(),
            &user.json()["user"]["is_anonymous"],
            &user.json()["user"]["id"]
        ),
        (200, &json!(false), &session["user"]["id"]),
        "{}",
        user.json()
    );
    assert_eq!(
        code(
            &guest
                .post(
                    "/auth/v1/anonymous/upgrade",
                    json!({"email": "b@example.com"})
                )
                .await
        ),
        "not_anonymous"
    );
    assert_eq!(p.sign_in("ada@example.com", PASSWORD).await.status, 200);
}

struct Say;
#[async_trait::async_trait]
impl pawabase_auth::Hooks for Say {
    async fn ask(
        &self,
        function: &str,
        payload: serde_json::Value,
    ) -> anyhow::Result<serde_json::Value> {
        Ok(match function {
            "choosy" => {
                json!({"allow": !payload["email"].as_str().unwrap_or_default().starts_with("bad"), "message": "Not you."})
            }
            "vague" => json!({"ok": true}),
            "slow" => {
                tokio::time::sleep(std::time::Duration::from_secs(30)).await;
                json!({"allow": true})
            }
            "adds" => {
                json!({"claims": {"plan": "gold", "roles": ["boss"], "sub": "someone"}, "roles": ["boss"], "sub": "someone", "org": "x"})
            }
            _ => anyhow::bail!("no such function"),
        })
    }
}
#[tokio::test(flavor = "multi_thread")]
async fn hooks_may_refuse_and_add_but_not_change_who() {
    let p = quiet("auth_hooks").await;
    pawabase_auth::set_hooks(std::sync::Arc::new(Say));
    let sign_up = async |email: &str| {
        p.client
            .post(
                "/auth/v1/signup",
                json!({"email": email, "password": PASSWORD}),
            )
            .await
    };
    p.set(json!({"hooks": {"before_signup": "choosy", "before_token": "adds"}}))
        .await;
    assert_eq!(code(&sign_up("bad@example.com").await), "signup_refused");
    let session = sign_up("good@example.com").await.json();
    let caller = p
        .app
        .keys()
        .caller(session["access_token"].as_str().unwrap())
        .unwrap();
    assert_eq!(
        (caller.id, caller.roles, caller.org.is_none()),
        (
            session["user"]["id"].as_str().unwrap().to_owned(),
            vec![],
            true
        )
    );
    assert_eq!(caller.claims["plan"], "gold");
    // broken, slow or unclear: nobody signs up, and tokens come without additions
    for hook in ["vague", "slow", "missing"] {
        p.set(json!({"hooks": {"before_signup": hook}})).await;
        assert!(
            sign_up("late@example.com").await.status.as_u16() >= 400,
            "{hook}"
        );
    }
    p.set(json!({"hooks": {"before_token": "missing"}})).await;
    assert_eq!(p.sign_in("good@example.com", PASSWORD).await.status, 200);
    assert_eq!(p.count("SELECT count(*) FROM auth.users").await, 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn odd_requests_are_refused_plainly() {
    let p = quiet("auth_odd").await;
    let (_, ada) = p.person("ada@example.com").await;
    for (client, method, path, body, want) in [
        (
            &p.client,
            "POST",
            "/auth/v1/signup",
            json!({"email": "x", "password": PASSWORD}),
            422,
        ),
        (
            &p.client,
            "POST",
            "/auth/v1/signup",
            json!({"email": "b@example.com", "password": "short"}),
            422,
        ),
        (&p.client, "POST", "/auth/v1/signup", json!([]), 422),
        (
            &p.client,
            "POST",
            "/auth/v1/token",
            json!({"grant_type": "magic"}),
            400,
        ),
        (
            &p.client,
            "POST",
            "/auth/v1/token",
            json!({"grant_type": "refresh_token", "refresh_token": "nope"}),
            401,
        ),
        (
            &p.client,
            "POST",
            "/auth/v1/token/exchange",
            json!({"code": "nope"}),
            400,
        ),
        (
            &p.client,
            "POST",
            "/auth/v1/verify",
            json!({"token": "\u{0}"}),
            400,
        ),
        (
            &ada,
            "PATCH",
            "/auth/v1/user",
            json!({"avatar_url": "javascript:alert(1)"}),
            422,
        ),
        (&ada, "PATCH", "/auth/v1/user", json!({"data": "text"}), 422),
        (&ada, "DELETE", "/auth/v1/sessions/nope", json!(null), 404),
        (
            &p.admin,
            "PATCH",
            "/auth/v1/manage/settings",
            json!({"redirect_urls": ["javascript:alert(1)"]}),
            422,
        ),
        (
            &p.admin,
            "PATCH",
            "/auth/v1/manage/settings",
            json!({"nonsense": 1}),
            422,
        ),
        (
            &p.admin,
            "PATCH",
            "/auth/v1/manage/users/nope",
            json!({"name": "x"}),
            404,
        ),
        (
            &p.admin,
            "GET",
            "/auth/v1/manage/users?page=-4&per_page=9999&q=%25",
            json!(null),
            200,
        ),
    ] {
        let answer = client.ask(method, path, body).await;
        assert_eq!(
            answer.status.as_u16(),
            want,
            "{method} {path} {}",
            answer.json()
        );
    }
    // a key is needed even to try
    assert_eq!(
        p.client
            .with("", None)
            .post("/auth/v1/signup", json!({}))
            .await
            .status,
        401
    );
    assert_eq!(
        p.client
            .with(PUBLISHABLE, None)
            .get("/auth/v1/settings")
            .await
            .json()["password_enabled"],
        true
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn many_at_once_do_not_wait_for_each_other_for_ever() {
    let p = quiet("auth_many").await;
    p.set(json!({"lockout": {"attempts": 100}})).await; // tries are counted before they are found right
    let (session, ada) = p.person("ada@example.com").await;
    let started = std::time::Instant::now();
    // far more than there are connections to the database
    let answers = futures::future::join_all((0..60).map(|i| {
        let (mut client, ada, token) = (
            p.client.clone(),
            ada.clone(),
            session["refresh_token"].clone(),
        );
        client.ip = format!("198.51.100.{i}");
        async move {
            match i % 3 {
                0 => {
                    client
                        .post(
                            "/auth/v1/token",
                            json!({"email": "ada@example.com", "password": PASSWORD}),
                        )
                        .await
                }
                1 => {
                    client
                        .post(
                            "/auth/v1/token",
                            json!({"grant_type": "refresh_token", "refresh_token": token}),
                        )
                        .await
                }
                _ => {
                    ada.ask(
                        "PATCH",
                        "/auth/v1/user",
                        json!({"name": format!("Ada {i}")}),
                    )
                    .await
                }
            }
        }
    }))
    .await;
    for answer in answers {
        assert_eq!(answer.status, 200, "{}", answer.json());
    }
    assert!(
        started.elapsed().as_secs() < 9,
        "requests waited for a connection until they gave up"
    );
}
