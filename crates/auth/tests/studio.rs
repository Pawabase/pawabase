//! Who may use Studio, and what is managed there.
mod common;
use common::*;
use kernel::{
    App,
    testing::{self, Client, PUBLISHABLE},
};
use serde_json::{Value, json};

#[tokio::test(flavor = "multi_thread")]
async fn the_first_admin_and_the_next() {
    let p = quiet("auth_studio").await;
    let nobody = p.client.with("", None);
    assert_eq!(
        nobody.get("/auth/v1/studio/state").await.json(),
        json!({"ready": false})
    );
    // the code is only in the log, so the test puts its own in its place
    p.run(&format!(
        "UPDATE auth.codes SET hash = '{}' WHERE purpose = 'first_admin'",
        kernel::crypto::sha256("the code")
    ))
    .await;
    let first = async |code: &str, email: &str| {
        nobody
            .post(
                "/auth/v1/studio/first",
                json!({"code": code, "email": email, "password": "long enough for this"}),
            )
            .await
    };
    assert_eq!(first("not it", "a@example.com").await.status, 400);
    let answers = futures::future::join_all(
        ["a@example.com", "b@example.com", "c@example.com"].map(|e| first("the code", e)),
    )
    .await;
    let good: Vec<_> = answers.iter().filter(|a| a.status == 200).collect();
    assert_eq!(
        (
            good.len(),
            p.count("SELECT count(*) FROM auth.admins").await
        ),
        (1, 1)
    );
    let email = good[0].json()["admin"]["email"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(
        nobody.get("/auth/v1/studio/state").await.json(),
        json!({"ready": true})
    );

    let sign_in = async |email: &str, password: &str| {
        nobody
            .post(
                "/auth/v1/studio/token",
                json!({"email": email, "password": password}),
            )
            .await
    };
    let (wrong, unknown) = (
        sign_in(&email, "wrong").await,
        sign_in("nobody@example.com", "wrong").await,
    );
    assert_eq!((wrong.status.as_u16(), wrong.json()), (400, unknown.json()));
    let session = sign_in(&email, "long enough for this").await.json();
    let boss = p.client.with("", session["access_token"].as_str());
    assert_eq!(boss.get("/auth/v1/manage/users").await.status, 200);
    let next = boss
        .post("/auth/v1/studio/refresh", Value::Null)
        .await
        .json();
    assert_eq!(
        p.client
            .with("", next["access_token"].as_str())
            .get("/auth/v1/manage/admins")
            .await
            .json()["total"],
        1
    );
    // an admin is not a person of the project, nor the other way round
    assert_eq!(
        p.client
            .with(PUBLISHABLE, session["access_token"].as_str())
            .get("/auth/v1/user")
            .await
            .status,
        401
    );
    assert_eq!(
        p.admin
            .post("/auth/v1/studio/refresh", Value::Null)
            .await
            .status,
        401
    );

    let me = session["admin"]["id"].as_str().unwrap();
    assert_eq!(
        code(
            &boss
                .ask(
                    "DELETE",
                    &format!("/auth/v1/manage/admins/{me}"),
                    Value::Null
                )
                .await
        ),
        "last_admin"
    );
    let other = boss
        .post(
            "/auth/v1/manage/admins",
            json!({"email": "second@example.com", "password": "long enough for this"}),
        )
        .await
        .json();
    let second = p.client.with(
        "",
        sign_in("second@example.com", "long enough for this")
            .await
            .json()["access_token"]
            .as_str(),
    );
    // two admins removing each other at once: one is left
    let (one, two) = futures::future::join(
        boss.ask(
            "DELETE",
            &format!("/auth/v1/manage/admins/{}", other["id"].as_str().unwrap()),
            Value::Null,
        ),
        second.ask(
            "DELETE",
            &format!("/auth/v1/manage/admins/{me}"),
            Value::Null,
        ),
    )
    .await;
    assert_eq!(
        p.count("SELECT count(*) FROM auth.admins").await,
        1,
        "{one:?} {two:?}"
    );
    let gone = if one.status == 204 { &second } else { &boss };
    assert_eq!(gone.get("/auth/v1/manage/users").await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_first_admin_from_the_settings() {
    drop(testing::app("auth_studio_env", &[pawabase_auth::MIGRATIONS]).await);
    let open = async |password: &str| {
        App::open(
            kernel::settings::Settings {
                admin_email: Some("Boss@example.com".into()),
                admin_password: Some(password.into()),
                ..testing::settings("auth_studio_env")
            },
            &[pawabase_auth::MIGRATIONS],
        )
        .await
        .unwrap()
    };
    assert!(pawabase_auth::install(&open("short").await).await.is_err());
    drop(
        pawabase_auth::install(&open("long enough for this").await)
            .await
            .unwrap(),
    );
    // starting again with another one changes nothing
    let app = open("another long one").await;
    let client = Client::new(&app, pawabase_auth::install(&app).await.unwrap(), "");
    assert_eq!(
        client
            .post(
                "/auth/v1/studio/token",
                json!({"email": "boss@example.com", "password": "another long one"})
            )
            .await
            .status,
        400
    );
    assert_eq!(
        client
            .post(
                "/auth/v1/studio/token",
                json!({"email": "boss@example.com", "password": "long enough for this"})
            )
            .await
            .status,
        200
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn managing() {
    let p = quiet("auth_manage").await;
    let ask = async |method: &str, path: &str, body: Value, want: u16| {
        let a = p
            .admin
            .ask(method, &format!("/auth/v1/manage/{path}"), body)
            .await;
        assert_eq!(a.status.as_u16(), want, "{method} {path} {}", a.json());
        a.json()
    };
    ask(
        "POST",
        "roles",
        json!({"key": "editor", "name": "Editor", "permissions": ["posts.write"]}),
        201,
    )
    .await;
    ask("POST", "roles", json!({"key": "editor"}), 409).await;
    ask(
        "PATCH",
        "settings",
        json!({"default_roles": ["nothing"]}),
        422,
    )
    .await;
    ask(
        "PATCH",
        "settings",
        json!({"default_roles": ["editor"], "password_policy": {"digit": true}}),
        200,
    )
    .await;
    ask("DELETE", "roles/editor", Value::Null, 409).await;
    ask(
        "POST",
        "users",
        json!({"email": "a@example.com", "password": "no number in it"}),
        422,
    )
    .await;
    let ada = ask("POST", "users", json!({"email": "a_da@example.com", "password": "number 1 in it", "name": "Ada", "app_metadata": {"plan": "x"}}), 201).await;
    assert_eq!(
        (&ada["roles"], &ada["email_verified"], ada.get("password")),
        (&json!(["editor"]), &json!(false), None)
    );
    ask("POST", "users", json!({"email": "A_DA@example.com"}), 409).await;
    ask(
        "POST",
        "users",
        json!({"email": "axda@example.com", "roles": []}),
        201,
    )
    .await;
    let id = ada["id"].as_str().unwrap();
    assert_eq!(
        ask("GET", "users?q=a_da", Value::Null, 200).await["total"],
        1,
        "an underscore is one"
    );
    assert_eq!(
        ask(
            "GET",
            "users?role=editor&blocked=false&per_page=1",
            Value::Null,
            200
        )
        .await["data"][0]["id"],
        id
    );
    assert_eq!(
        p.sign_in("a_da@example.com", "number 1 in it").await.status,
        200
    );
    assert_eq!(
        ask("GET", &format!("users/{id}/sessions"), Value::Null, 200).await["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        ask("POST", &format!("users/{id}/sign-out"), Value::Null, 200).await["ended"],
        1
    );
    // a new address is not confirmed by the old one having been
    ask(
        "PATCH",
        &format!("users/{id}"),
        json!({"email_verified": true}),
        200,
    )
    .await;
    assert_eq!(
        ask(
            "PATCH",
            &format!("users/{id}"),
            json!({"email": "new@example.com"}),
            200
        )
        .await["email_verified"],
        false
    );
    p.sign_in("new@example.com", "wrong").await;
    let tries = ask(
        "GET",
        &format!("history?user={id}&success=false"),
        Value::Null,
        200,
    )
    .await;
    assert_eq!(
        (&tries["total"], &tries["data"][0]["kind"]),
        (&json!(1), &json!("sign_in"))
    );
    // a provider keeps its secret, and shows only that there is one
    ask("PUT", "providers/google", json!({"client_id": "x"}), 422).await;
    ask(
        "PUT",
        "providers/google",
        json!({"client_id": "x", "client_secret": "s3cret"}),
        200,
    )
    .await;
    ask("PUT", "providers/google", json!({"enabled": false}), 200).await;
    let all = ask("GET", "providers", Value::Null, 200).await;
    assert!(
        all["data"][0]["has_secret"] == true
            && all["data"][0]["enabled"] == false
            && !all.to_string().contains("s3cret"),
        "{all}"
    );
    ask(
        "PUT",
        "providers/apple",
        json!({"client_id": "x", "client_secret": "y"}),
        422,
    )
    .await;
    ask(
        "PUT",
        "providers/microsoft",
        json!({"client_id": "x", "client_secret": "y", "tenant": "../evil"}),
        422,
    )
    .await;
    ask(
        "PUT",
        "providers/own",
        json!({"client_id": "x", "client_secret": "y"}),
        422,
    )
    .await;
    assert_eq!(p.count("SELECT count(*) FROM pb.audit WHERE details::text LIKE '%s3cret%' OR details::text LIKE '%number 1%'").await, 0);
    assert_eq!(
        ask("POST", "email/test", json!({"to": "a@example.com"}), 409).await["error"],
        "email_not_set_up"
    );
}
