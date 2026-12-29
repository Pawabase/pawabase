//! Callers without a session (people's own keys and machines), the devices people sign in from,
//! and what is kept about one person.
use crate::common::*;
use serde_json::{Value, json};

/// The status an address answers when it is asked with a key or token.
async fn status(p: &Project, token: &str, path: &str) -> u16 {
    p.client
        .with(pawabase::engine::testing::PUBLISHABLE, Some(token))
        .get(path)
        .await
        .status
        .as_u16()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_persons_own_keys() {
    let p = quiet("auth_own_keys").await;
    let (session, ada) = p.person("ada@example.com").await;
    let new = json!({"name": "laptop"});
    assert_eq!(code(&ada.post("/auth/v1/user/api-keys", new.clone()).await), "api_keys_disabled");
    p.set(json!({"api_keys": {"enabled": true, "max_per_user": 2, "max_days": 30}})).await;
    let made = ada.post("/auth/v1/user/api-keys", new.clone()).await;
    assert_eq!(made.status, 201, "{}", made.json());
    let (key, id) = (made.json()["key"].clone(), made.json()["id"].clone());
    let key = key.as_str().unwrap();
    assert!(key.starts_with("pbu_"));
    assert!(made.json()["expires_at"].is_string(), "30 days when nothing was asked");
    let too_long = json!({"name": "x", "expires_in_days": 31});
    assert_eq!(ada.post("/auth/v1/user/api-keys", too_long).await.status, 422);

    // it is them, but cannot change the account or make more keys
    let as_key = p.client.with(pawabase::engine::testing::PUBLISHABLE, Some(key));
    assert_eq!(as_key.get("/auth/v1/user").await.json()["id"], session["user"]["id"]);
    for refused in [
        as_key.ask("PATCH", "/auth/v1/user", json!({"name": "Eve"})).await,
        as_key.post("/auth/v1/user/api-keys", new.clone()).await,
        as_key.post("/auth/v1/logout", json!({"scope": "global"})).await,
    ] {
        assert_eq!(code(&refused), "session_needed");
    }

    assert_eq!(ada.post("/auth/v1/user/api-keys", new.clone()).await.status, 201);
    assert_eq!(code(&ada.post("/auth/v1/user/api-keys", new).await), "too_many_keys");
    let listed = ada.get("/auth/v1/user/api-keys").await.json();
    assert_eq!(listed["data"].as_array().unwrap().len(), 2);
    assert!(!listed.to_string().contains(key));

    // nobody else's key can be taken back
    let (_, bob) = p.person("bob@example.com").await;
    let path = format!("/auth/v1/user/api-keys/{}", id.as_str().unwrap());
    assert_eq!(bob.ask("DELETE", &path, Value::Null).await.status, 404);
    assert_eq!(ada.ask("DELETE", &path, Value::Null).await.status, 204);
    assert_eq!(status(&p, key, "/auth/v1/user").await, 401);
    assert_eq!(status(&p, "pbu_made-up-and-wrong", "/auth/v1/user").await, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_blocked_person_has_no_keys() {
    let p = quiet("auth_blocked_keys").await;
    p.set(json!({"api_keys": {"enabled": true}})).await;
    let (session, ada) = p.person("ada@example.com").await;
    let made = ada.post("/auth/v1/user/api-keys", json!({"name": "a"})).await.json();
    let key = made["key"].as_str().unwrap();
    assert_eq!(status(&p, key, "/auth/v1/user").await, 200);
    let path = format!("/auth/v1/manage/users/{}", session["user"]["id"].as_str().unwrap());
    p.admin.ask("PATCH", &path, json!({"blocked": true})).await;
    assert_eq!(status(&p, key, "/auth/v1/user").await, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn machines() {
    let p = quiet("auth_machines").await;
    let new = json!({"name": "support-agent", "kind": "agent", "roles": ["helper"], "permissions": ["orders:read", "orders:write"]});
    assert_eq!(
        code(&p.admin.post("/auth/v1/manage/machines", new.clone()).await),
        "machines_disabled"
    );
    p.set(json!({"machines": {"enabled": true}})).await;
    assert_eq!(
        p.admin.post("/auth/v1/manage/machines", new.clone()).await.status,
        422,
        "no such role"
    );
    p.admin
        .post("/auth/v1/manage/roles", json!({"key": "helper", "permissions": ["chat:read"]}))
        .await;
    let made = p.admin.post("/auth/v1/manage/machines", new.clone()).await;
    assert_eq!(made.status, 201, "{}", made.json());
    assert_eq!(p.admin.post("/auth/v1/manage/machines", new).await.status, 409);
    assert_eq!(p.client.get("/auth/v1/manage/machines").await.status, 403);
    let id = made.json()["id"].as_str().unwrap().to_owned();
    let at = format!("/auth/v1/manage/machines/{id}");
    let key = p.admin.post(&format!("{at}/keys"), json!({"scopes": ["orders:*"]})).await.json();
    let whole = p.admin.post(&format!("{at}/keys"), json!({})).await.json();

    let trade = async |key: &Value, scope: &str| {
        let body = json!({"grant_type": "client_credentials", "client_id": id, "client_secret": key["key"], "scope": scope});
        p.client.post("/auth/v1/token", body).await
    };
    let token = trade(&key, "").await.json();
    assert_eq!(token["scope"], "orders:read orders:write", "{token}");
    assert_eq!(trade(&whole, "").await.json()["scope"], "chat:read orders:read orders:write");
    assert_eq!(trade(&key, "orders:read users:write").await.json()["scope"], "orders:read");
    assert_eq!(code(&trade(&json!({"key": "pbm_wrong"}), "").await), "invalid_client");

    let access = token["access_token"].as_str().unwrap();
    let caller = p.app.keys().caller(access).unwrap();
    assert_eq!((caller.kind.as_str(), caller.id.as_str()), ("machine", id.as_str()));
    assert!(caller.roles.is_empty(), "a limited key has no roles");
    assert_eq!(status(&p, access, "/auth/v1/user").await, 403);
    // stopped: its keys and the tokens it got
    let of_key = key["key"].as_str().unwrap();
    assert_eq!(status(&p, of_key, "/auth/v1/user").await, 403, "known, but nobody's account");
    p.admin.ask("PATCH", &at, json!({"disabled": true})).await;
    assert_eq!(status(&p, of_key, "/auth/v1/settings").await, 401);
    assert_eq!(status(&p, access, "/auth/v1/settings").await, 401);
    p.admin.ask("PATCH", &at, json!({"disabled": false})).await;
    assert_eq!(status(&p, of_key, "/auth/v1/settings").await, 200);
    assert_eq!(status(&p, access, "/auth/v1/settings").await, 200);
    let one = format!("{at}/keys/{}", key["id"].as_str().unwrap());
    assert_eq!(p.admin.ask("DELETE", &one, Value::Null).await.status, 204);
    assert_eq!(status(&p, access, "/auth/v1/settings").await, 401);
    assert_eq!(p.admin.ask("DELETE", &at, Value::Null).await.status, 204);
    assert_eq!(status(&p, whole["key"].as_str().unwrap(), "/auth/v1/settings").await, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn devices_are_known_again() {
    let p = with_mail("auth_devices").await;
    p.set(json!({"devices": {"notify_new": true, "max_per_user": 2}})).await;
    let (session, ada) = p.person("ada@example.com").await;
    let from = async |device: &str| {
        let body =
            json!({"grant_type": "password", "email": "ada@example.com", "password": PASSWORD});
        p.client.header("x-device-id", device).post("/auth/v1/token", body).await
    };
    from("a-phone-in-a-pocket").await;
    let mail = p.mail.next("ada@example.com").await;
    assert!(mail.contains("just signed in as"), "{mail}");
    from("a-phone-in-a-pocket").await;
    let listed = ada.get("/auth/v1/user/devices").await.json();
    assert_eq!(listed["data"].as_array().unwrap().len(), 2);
    assert_eq!(listed["data"][0]["sign_ins"], 2);
    from("another-phone-entirely").await;
    assert_eq!(p.count("SELECT count(*) FROM auth.devices").await, 2);
    let all = p.admin.get("/auth/v1/manage/devices").await.json();
    assert_eq!(all["data"][0]["user_email"], "ada@example.com");
    let (user, device) = (&session["user"]["id"], &all["data"][0]["id"]);
    let path = format!(
        "/auth/v1/manage/users/{}/devices/{}",
        user.as_str().unwrap(),
        device.as_str().unwrap()
    );
    assert_eq!(p.admin.ask("DELETE", &path, Value::Null).await.status, 204);
    assert_eq!(p.count("SELECT count(*) FROM auth.devices").await, 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_person_is_handed_over_and_forgotten() {
    let p = with_mail("auth_erase").await;
    let (session, ada) = p.person("ada@example.com").await;
    p.person("bob@example.com").await;
    p.client.post("/auth/v1/recover", json!({"email": "ada@example.com"})).await;
    p.mail.next("ada@example.com").await;
    let id = session["user"]["id"].as_str().unwrap();
    let at = format!("/auth/v1/manage/users/{id}");
    let answer = p.admin.post(&format!("{at}/export"), json!({})).await;
    assert_eq!(answer.status, 200, "{}", answer.json());
    let data = &answer.json()["data"];
    assert_eq!(data["profile"]["email"], "ada@example.com");
    assert_eq!(data["sessions"].as_array().unwrap().len(), 1);
    assert_eq!(data["emails"].as_array().unwrap().len(), 1, "{data}");
    assert!(!data.to_string().contains("$argon2"));

    let wrong = p.admin.post(&format!("{at}/erase"), json!({"confirm": "bob@example.com"})).await;
    assert_eq!(code(&wrong), "not_confirmed");
    let done = p.admin.post(&format!("{at}/erase"), json!({"confirm": "Ada@example.com"})).await;
    assert_eq!(done.status, 200, "{}", done.json());
    assert_eq!(ada.get("/auth/v1/user").await.status, 401);
    // events that were not told yet are told first
    tokio::time::sleep(std::time::Duration::from_secs(13)).await;
    for table in [
        "auth.users",
        "auth.history",
        "auth.codes",
        "auth.data_requests",
        "auth.org_audit",
        "mail.messages",
        "pb.jobs",
        "pb.events",
        "pb.audit",
    ] {
        let left = p
            .count(&format!(
                "SELECT count(*) FROM {table} t WHERE t::text ILIKE '%ada@example.com%'"
            ))
            .await;
        assert_eq!(left, 0, "{table}");
    }
    assert!(p.count("SELECT count(*) FROM auth.history WHERE email = 'bob@example.com'").await > 0);
    let requests = p.admin.get("/auth/v1/manage/data-requests").await.json();
    assert_eq!(requests["data"].as_array().unwrap().len(), 2);
    assert_eq!(requests["data"][0]["result"]["accounts"], 1);
}
