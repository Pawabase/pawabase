//! What an admin asks of people: their passwords, the questions at sign-up, the terms, a second
//! step, and tokens for other services.
use crate::common::*;
use ax1s_http::{Axis, get, options};
use serde_json::{Value, json};

/// Stands for the service that knows leaked passwords. The hash of "correct horse battery" is in
/// it, and a made-up line for every other.
#[get("/range/{start}")]
async fn range(start: String) -> String {
    let hash = {
        use sha1::Digest;
        hex::encode_upper(sha1::Sha1::digest(PASSWORD))
    };
    let known =
        if hash.starts_with(&start) { format!("{}:12\r\n", &hash[5..]) } else { String::new() };
    format!("{known}0000000000000000000000000000000000A:0\r\n")
}

#[tokio::test(flavor = "multi_thread")]
async fn passwords_that_leaked_or_were_used() {
    let door = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = door.local_addr().unwrap().port();
    drop(door);
    tokio::spawn(Axis::new(options! { routes: [range] }).listen(("127.0.0.1", port)));
    let p = quiet_with("auth_leaks", |s| {
        s.leaked_passwords_url = format!("http://127.0.0.1:{port}");
    })
    .await;
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    p.person("ada@example.com").await;
    p.set(json!({"password_policy": {"check_leaks": true, "history": 2}})).await;
    let sent = |password: &str| json!({"email": "bob@example.com", "password": password});
    assert_eq!(code(&p.client.post("/auth/v1/signup", sent(PASSWORD)).await), "weak_password");
    assert_eq!(p.client.post("/auth/v1/signup", sent("nobody knows this")).await.status, 201);

    // the last two cannot come back, the one before them can
    let ada = p.token(&p.sign_in("ada@example.com", PASSWORD).await.json());
    let change = async |from: &str, to: &str| {
        ada.ask("PATCH", "/auth/v1/user", json!({"password": to, "current_password": from})).await
    };
    p.set(json!({"password_policy": {"check_leaks": false}})).await;
    assert_eq!(code(&change(PASSWORD, PASSWORD).await), "weak_password");
    assert_eq!(change(PASSWORD, "the second one").await.status, 200);
    assert_eq!(code(&change("the second one", PASSWORD).await), "weak_password");
    assert_eq!(change("the second one", "the third one").await.status, 200);
    assert_eq!(change("the third one", PASSWORD).await.status, 200);
    assert!(p.count("SELECT count(*) FROM auth.old_passwords").await <= 2);
}

#[tokio::test(flavor = "multi_thread")]
async fn passwords_run_out() {
    let p = quiet("auth_no_mail_expiry").await;
    let expiry = json!({"password_policy": {"max_age_days": 30}});
    let refused = p.admin.ask("PATCH", "/auth/v1/manage/settings", expiry.clone()).await;
    assert_eq!(refused.status, 422, "nobody could choose a new one without mail");

    let p = with_mail("auth_expiry").await;
    p.set(expiry).await;
    p.person("ada@example.com").await;
    p.run("UPDATE auth.users SET password_changed_at = now() - interval '31 days'").await;
    assert_eq!(code(&p.sign_in("ada@example.com", PASSWORD).await), "password_expired");
    assert_eq!(code(&p.sign_in("ada@example.com", "wrong").await), "invalid_credentials");
    p.client.post("/auth/v1/recover", json!({"email": "ada@example.com"})).await;
    let mail = p.mail.next("ada@example.com").await;
    let token = mail.split("token=").nth(1).unwrap().split(['&', '\r', '\n', ' ']).next().unwrap();
    let new = json!({"token": token, "password": "a brand new one"});
    assert_eq!(p.client.post("/auth/v1/recover/confirm", new).await.status, 200);
    assert_eq!(p.sign_in("ada@example.com", "a brand new one").await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn questions_at_sign_up() {
    let p = quiet("auth_questions").await;
    p.set(json!({"signup_form": {
        "sign_in_with": ["email", "username", "phone"],
        "attributes": {"given_name": "required", "birthdate": "optional"},
        "custom": [
            {"key": "plan", "label": "Plan", "type": "select", "options": ["Free", "Pro"], "required": true},
            {"key": "seats", "label": "Seats", "type": "number", "min": 1, "max": 5},
        ],
        "locked": ["plan", "username"],
        "claims": ["plan"],
    }})).await;
    let shown = p.client.get("/auth/v1/settings").await.json();
    assert_eq!(shown["signup_form"]["fields"].as_array().unwrap().len(), 6, "{shown}");

    let mut sent = json!({"email": "ada@example.com", "password": PASSWORD, "username": "ada",
        "phone": "+234 (0) 801-234-5678", "data": {"plan": "Gold", "seats": 9, "birthdate": "2999-01-01"}});
    let refused = p.client.post("/auth/v1/signup", sent.clone()).await;
    assert_eq!(code(&refused), "profile_incomplete");
    assert_eq!(refused.json()["details"].as_array().unwrap().len(), 4, "{}", refused.json());
    sent["data"] = json!({"plan": "Free", "seats": "3", "given_name": "Ada", "own": [1]});
    let made = p.client.post("/auth/v1/signup", sent.clone()).await;
    assert_eq!(made.status, 201, "{}", made.json());
    let user = &made.json()["user"];
    assert_eq!(user["phone"], "+23408012345678");
    assert_eq!(user["name"], "Ada");
    assert_eq!(user["user_metadata"]["seats"], 3);
    assert_eq!(user["user_metadata"]["own"], json!([1]));
    sent["email"] = json!("eve@example.com");
    sent["username"] = json!("eve");
    assert_eq!(code(&p.client.post("/auth/v1/signup", sent).await), "phone_taken");

    // any of the three names the account, and all of them count as the same tries
    for name in ["ADA", "+234 0 801 234 5678", "ada@example.com"] {
        assert_eq!(p.sign_in(name, PASSWORD).await.status, 200, "{name}");
    }
    p.set(json!({"lockout": {"attempts": 3}})).await;
    for name in ["ada", "ada@example.com", "+23408012345678"] {
        assert_eq!(code(&p.sign_in(name, "wrong").await), "invalid_credentials");
    }
    assert_eq!(code(&p.sign_in("ada", PASSWORD).await), "locked_out");

    // only an admin changes what is locked, and only what is listed is in the token
    let ada = p.token(&made.json());
    let change = async |data: Value| ada.ask("PATCH", "/auth/v1/user", data).await;
    assert_eq!(code(&change(json!({"data": {"plan": "Pro"}})).await), "profile_incomplete");
    assert_eq!(code(&change(json!({"username": "queen"})).await), "field_locked");
    assert_eq!(code(&change(json!({"data": {"seats": 50}})).await), "profile_incomplete");
    assert_eq!(change(json!({"data": {"plan": "Free", "seats": 5}})).await.status, 200);
    let token = made.json()["access_token"].as_str().unwrap().to_owned();
    let caller = p.app.keys().caller(&token).unwrap();
    assert_eq!(json!(caller.profile), json!({"plan": "Free"}));

    // a project that does not take usernames does not say whether one is right
    p.set(json!({"signup_form": {"sign_in_with": ["email"]}, "lockout": {"attempts": 10}})).await;
    p.app.limits.forget(&pawabase::auth::counted("password", "ada@example.com"));
    assert_eq!(code(&p.sign_in("ada", PASSWORD).await), "invalid_credentials");
}

#[tokio::test(flavor = "multi_thread")]
async fn terms_are_accepted() {
    let p = quiet("auth_terms").await;
    let terms = |version: &str| {
        json!({"terms": {"version": version, "documents": [
            {"key": "terms", "label": "Terms", "url": "https://example.com/terms", "required": true},
            {"key": "cookies", "label": "Cookies", "url": "https://example.com/cookies"},
        ]}})
    };
    let (_, old) = p.person("old@example.com").await;
    p.set(terms("1")).await;
    let sent = json!({"email": "ada@example.com", "password": PASSWORD});
    assert_eq!(code(&p.client.post("/auth/v1/signup", sent.clone()).await), "terms_not_accepted");
    let mut sent = sent;
    sent["accepted_terms"] = json!(true);
    let made = p.client.post("/auth/v1/signup", sent).await.json();
    assert_eq!(made["terms_due"], false, "{made}");
    assert_eq!(made["user"]["app_metadata"]["consent"]["version"], "1");
    let ada = p.token(&made);

    // someone from before, and everyone after a new version, is asked
    assert_eq!(old.get("/auth/v1/user").await.json()["terms_due"], true);
    p.set(terms("2")).await;
    assert_eq!(ada.get("/auth/v1/user").await.json()["terms_due"], true);
    assert_eq!(ada.post("/auth/v1/user/terms", json!({})).await.json()["terms_due"], false);
    // nobody writes it themselves
    let own = json!({"app_metadata": {"consent": {"version": "2"}}, "data": {"consent": 1}});
    old.ask("PATCH", "/auth/v1/user", own).await;
    assert_eq!(old.get("/auth/v1/user").await.json()["terms_due"], true);
}

#[tokio::test(flavor = "multi_thread")]
async fn only_admins_need_a_second_step() {
    let p = quiet("auth_admins_mfa").await;
    for email in ["ada@example.com", "bob@example.com", "owner@example.com"] {
        p.person(email).await;
    }
    let owner = p.token(&p.sign_in("owner@example.com", PASSWORD).await.json());
    assert_eq!(
        owner.post("/auth/v1/orgs", json!({"name": "Acme", "slug": "acme"})).await.status,
        201
    );
    p.admin.post("/auth/v1/manage/roles", json!({"key": "admin", "name": "Admin"})).await;
    p.run("INSERT INTO auth.user_roles SELECT id, 'admin' FROM auth.users WHERE email = 'ada@example.com'").await;
    p.set(json!({"mfa": {"required_admins": true}})).await;
    assert_eq!(code(&p.sign_in("ada@example.com", PASSWORD).await), "mfa_setup_required");
    assert_eq!(code(&p.sign_in("owner@example.com", PASSWORD).await), "mfa_setup_required");
    assert_eq!(p.sign_in("bob@example.com", PASSWORD).await.status, 200);
    p.set(json!({"mfa": {"grace_days": 7}})).await;
    assert_eq!(p.sign_in("ada@example.com", PASSWORD).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn tokens_for_other_services() {
    let p = quiet("auth_profiles").await;
    let (session, ada) = p.person("ada@example.com").await;
    let id = &session["user"]["id"];
    let profile = |audience: &str| {
        json!({"name": "analytics", "audience": audience, "ttl": 60, "claims": [
            {"name": "who", "source": "user.email", "required": true},
            {"name": "plan", "source": "user.app_metadata.billing.plan", "fallback": "free"},
            {"name": "fixed", "kind": "value", "value": [1, 2]},
        ]})
    };
    // one for ourselves would be a way in
    for ours in ["pawabase", "pawabase-studio", "Pawabase"] {
        let answer = p
            .admin
            .ask("PATCH", "/auth/v1/manage/settings", json!({"token_profiles": [profile(ours)]}))
            .await;
        assert_eq!(answer.status, 422, "{ours}");
    }
    p.set(json!({"token_profiles": [profile("https://stats.example.com")]})).await;
    let ask = json!({"profile": "analytics"});
    assert_eq!(p.client.post("/auth/v1/token-profiles/issue", ask.clone()).await.status, 401);
    let given = ada.post("/auth/v1/token-profiles/issue", ask.clone()).await.json();
    let token = given["token"].as_str().unwrap_or_else(|| panic!("{given}"));
    let claims: Value = p.app.keys().check(token, "https://stats.example.com").unwrap();
    assert_eq!(
        (&claims["who"], &claims["plan"], &claims["sub"]),
        (&json!("ada@example.com"), &json!("free"), id)
    );
    assert_eq!(claims["fixed"], json!([1, 2]));
    // it opens nothing here
    assert_eq!(
        p.client
            .with(pawabase::engine::testing::PUBLISHABLE, Some(token))
            .get("/auth/v1/user")
            .await
            .status,
        401
    );
    let preview = json!({"profile": profile("x"), "user_id": id});
    let shown = p.admin.post("/auth/v1/manage/token-profiles/preview", preview.clone()).await;
    assert_eq!(shown.json()["claims"]["who"], "ada@example.com");
    assert_eq!(p.client.post("/auth/v1/manage/token-profiles/preview", preview).await.status, 403);
    p.set(json!({"mfa": {"enabled": true}, "token_profiles": [{"name": "analytics", "audience": "x", "require_mfa": true}]})).await;
    assert_eq!(code(&ada.post("/auth/v1/token-profiles/issue", ask).await), "mfa_needed");
}
