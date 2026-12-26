//! Organizations: nobody gives out what they do not have, and nobody outside learns anything.
mod common;
use common::*;
use kernel::testing::Client;
use serde_json::{Value, json};

async fn org(p: &Project, owner: &Client) {
    let made = owner
        .post("/auth/v1/orgs", json!({"slug": "acme", "name": "Acme"}))
        .await;
    assert_eq!(
        (made.status.as_u16(), &made.json()["role"]),
        (201, &json!("owner")),
        "{}",
        made.json()
    );
    let _ = p;
}
/// Invites someone and accepts for them, through the mail.
async fn join(p: &Project, by: &Client, who: &Client, email: &str, role: &str) {
    let invited = by
        .post(
            "/auth/v1/orgs/acme/invitations",
            json!({"email": email, "role": role}),
        )
        .await;
    assert_eq!(invited.status, 201, "{}", invited.json());
    let joined = who
        .post(
            "/auth/v1/invitations/accept",
            json!({"token": token_in(&p.mail.next(email).await)}),
        )
        .await;
    assert_eq!(joined.json()["role"], role, "{}", joined.json());
}
fn token_in(mail: &str) -> String {
    mail.split("invitation_token=").nth(1).map_or_else(
        || link_token(mail),
        |rest| {
            rest.split(|c: char| !(c.is_ascii_alphanumeric() || c == '-' || c == '_'))
                .next()
                .unwrap()
                .to_owned()
        },
    )
}

#[tokio::test(flavor = "multi_thread")]
async fn members_and_what_they_may() {
    let p = with_mail("auth_orgs").await;
    let ((_, ada), (bob_session, bob), (eve_session, eve)) = (
        p.person("ada@example.com").await,
        p.person("bob@example.com").await,
        p.person("eve@example.com").await,
    );
    let (bob_id, eve_id) = (
        bob_session["user"]["id"].as_str().unwrap(),
        eve_session["user"]["id"].as_str().unwrap(),
    );
    org(&p, &ada).await;
    assert_eq!(
        code(
            &eve.post("/auth/v1/orgs", json!({"slug": "acme", "name": "Mine"}))
                .await
        ),
        "slug_taken"
    );
    // from outside it is as if it were not there
    for path in [
        "acme",
        "acme/members",
        "acme/invitations",
        "acme/audit",
        "nothing",
    ] {
        let a = eve.get(&format!("/auth/v1/orgs/{path}")).await;
        assert_eq!((a.status.as_u16(), code(&a)), (404, "org_not_found".into()));
    }

    // an invitation is for one address, and works once
    ada.post(
        "/auth/v1/orgs/acme/invitations",
        json!({"email": "bob@example.com", "role": "admin"}),
    )
    .await;
    let token = token_in(&p.mail.next("bob@example.com").await);
    assert_eq!(
        code(
            &eve.post("/auth/v1/invitations/accept", json!({"token": token}))
                .await
        ),
        "wrong_account"
    );
    let answers = futures::future::join_all(
        (0..4).map(|_| bob.post("/auth/v1/invitations/accept", json!({"token": token}))),
    )
    .await;
    assert_eq!(answers.iter().filter(|a| a.status == 200).count(), 1);
    // an admin makes no owners and cannot touch them
    let ada_id = ada.get("/auth/v1/user").await.json()["id"]
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(
        bob.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/members/{bob_id}"),
            json!({"role": "owner"})
        )
        .await
        .status,
        403
    );
    assert_eq!(
        bob.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/members/{ada_id}"),
            json!({"role": "viewer"})
        )
        .await
        .status,
        403
    );
    assert_eq!(
        bob.ask(
            "DELETE",
            &format!("/auth/v1/orgs/acme/members/{ada_id}"),
            Value::Null
        )
        .await
        .status,
        403
    );
    assert_eq!(
        bob.post(
            "/auth/v1/orgs/acme/invitations",
            json!({"email": "x@example.com", "role": "owner"})
        )
        .await
        .status,
        403
    );
    assert_eq!(
        bob.ask("DELETE", "/auth/v1/orgs/acme", Value::Null)
            .await
            .status,
        403
    );
    // the last owner stays one
    assert_eq!(
        code(
            &ada.ask(
                "DELETE",
                &format!("/auth/v1/orgs/acme/members/{ada_id}"),
                Value::Null
            )
            .await
        ),
        "last_owner"
    );
    assert_eq!(
        code(
            &ada.ask(
                "PUT",
                &format!("/auth/v1/orgs/acme/members/{ada_id}"),
                json!({"role": "member"})
            )
            .await
        ),
        "last_owner"
    );

    // a member of nothing much
    join(&p, &ada, &eve, "eve@example.com", "member").await;
    for (method, path, body) in [
        ("PATCH", "", json!({"name": "x"})),
        ("POST", "/invitations", json!({"email": "x@example.com"})),
        ("PUT", "/roles/own", json!({"name": "x"})),
        ("POST", "/teams", json!({"slug": "ab", "name": "x"})),
        ("PATCH", "/security", json!({"require_mfa": false})),
        ("GET", "/audit", Value::Null),
        ("POST", "/transfer", json!({"user_id": eve_id})),
    ] {
        assert_eq!(
            eve.ask(method, &format!("/auth/v1/orgs/acme{path}"), body)
                .await
                .status,
            403,
            "{method} {path}"
        );
    }
    assert_eq!(
        eve.get("/auth/v1/orgs/acme/members?per_page=2")
            .await
            .json()["total"],
        3
    );

    // the token says where they work now, and stops when they are not in it any more
    let switch = async |session: &Value, org: Value| {
        p.client.post("/auth/v1/token", json!({"grant_type": "refresh_token", "refresh_token": session["refresh_token"], "org": org})).await
    };
    let working = switch(&eve_session, json!("acme")).await.json();
    let at = p
        .app
        .keys()
        .caller(working["access_token"].as_str().unwrap())
        .unwrap()
        .org
        .unwrap();
    assert_eq!(
        (at.slug.as_str(), at.role.as_str(), at.permissions.len()),
        ("acme", "member", 0)
    );
    assert_eq!(
        code(&switch(&working, json!("elsewhere")).await),
        "org_not_found"
    );
    assert_eq!(
        bob.ask(
            "DELETE",
            &format!("/auth/v1/orgs/acme/members/{eve_id}"),
            Value::Null
        )
        .await
        .status,
        204
    );
    let next = p.refresh(&working["refresh_token"]).await.json();
    assert!(
        p.app
            .keys()
            .caller(next["access_token"].as_str().unwrap())
            .unwrap()
            .org
            .is_none(),
        "a switch that failed used the token up, or they are still in it"
    );

    assert_eq!(
        ada.post("/auth/v1/orgs/acme/transfer", json!({"user_id": bob_id}))
            .await
            .json(),
        json!({"owner": bob_id, "your_role": "admin"})
    );
    assert_eq!(
        bob.get("/auth/v1/orgs/acme/audit?limit=2").await.json()["data"][0]["action"],
        "transferred"
    );
    assert_eq!(
        bob.ask("DELETE", "/auth/v1/orgs/acme", Value::Null)
            .await
            .status,
        204
    );
    assert_eq!(ada.get("/auth/v1/orgs").await.json()["data"], json!([]));
}

#[tokio::test(flavor = "multi_thread")]
async fn roles_teams_and_seats() {
    let p = with_mail("auth_orgs_roles").await;
    p.set(json!({"orgs": {"permissions": [{"key": "invoices.read"}, {"key": "invoices.write"}]}}))
        .await;
    let ((_, ada), (bob_session, bob), (_, eve)) = (
        p.person("ada@example.com").await,
        p.person("bob@example.com").await,
        p.person("eve@example.com").await,
    );
    let bob_id = bob_session["user"]["id"].as_str().unwrap();
    org(&p, &ada).await;
    let save = async |who: &Client, key: &str, permissions: Value| {
        who.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/roles/{key}"),
            json!({"name": key, "permissions": permissions}),
        )
        .await
    };
    assert_eq!(save(&ada, "books", json!(["invoices.*"])).await.status, 200);
    assert_eq!(
        save(
            &ada,
            "lead",
            json!(["org:roles.manage", "org:teams.manage", "org:members.manage"])
        )
        .await
        .status,
        200
    );
    assert_eq!(save(&ada, "admin", json!([])).await.status, 409);
    assert_eq!(
        save(&ada, "odd", json!(["nothing.like.it"])).await.status,
        422
    );
    join(&p, &ada, &bob, "bob@example.com", "lead").await;
    // someone who manages roles and teams cannot reach the invoices through either
    assert_eq!(
        save(&bob, "sneaky", json!(["invoices.read"])).await.status,
        403
    );
    assert_eq!(save(&bob, "books", json!([])).await.status, 403);
    assert_eq!(
        bob.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/members/{bob_id}"),
            json!({"role": "books"})
        )
        .await
        .status,
        403
    );
    assert_eq!(
        bob.post(
            "/auth/v1/orgs/acme/teams",
            json!({"slug": "money", "name": "Money", "role": "books"})
        )
        .await
        .status,
        403
    );
    assert_eq!(
        ada.post(
            "/auth/v1/orgs/acme/teams",
            json!({"slug": "money", "name": "Money", "role": "books"})
        )
        .await
        .status,
        201
    );
    assert_eq!(
        bob.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/teams/money/members/{bob_id}"),
            Value::Null
        )
        .await
        .status,
        403
    );
    assert_eq!(
        ada.post(
            "/auth/v1/orgs/acme/teams",
            json!({"slug": "top", "name": "Top", "role": "owner"})
        )
        .await
        .status,
        422
    );
    assert_eq!(
        ada.ask(
            "PUT",
            &format!("/auth/v1/orgs/acme/teams/money/members/{bob_id}"),
            Value::Null
        )
        .await
        .status,
        204
    );
    let mine = bob.get("/auth/v1/orgs/acme").await.json();
    assert!(
        mine["permissions"]
            .as_array()
            .unwrap()
            .contains(&json!("invoices.write"))
            && mine["my_teams"] == json!(["money"]),
        "{mine}"
    );
    assert_eq!(
        code(
            &ada.ask("DELETE", "/auth/v1/orgs/acme/roles/books", Value::Null)
                .await
        ),
        "role_in_use"
    );

    // the seats are counted while joining, not only while inviting
    let id = mine["id"].as_i64().unwrap();
    assert_eq!(
        ada.post(
            "/auth/v1/orgs/acme/invitations",
            json!({"email": "eve@example.com"})
        )
        .await
        .status,
        201
    );
    assert_eq!(
        p.admin
            .ask(
                "PATCH",
                &format!("/auth/v1/manage/orgs/{id}"),
                json!({"max_members": 2})
            )
            .await
            .json()["members"],
        2
    );
    let token = token_in(&p.mail.next("eve@example.com").await);
    assert_eq!(
        code(
            &eve.post("/auth/v1/invitations/accept", json!({"token": token}))
                .await
        ),
        "seat_limit"
    );
    p.admin
        .ask(
            "PATCH",
            &format!("/auth/v1/manage/orgs/{id}"),
            json!({"max_members": null, "suspended": true}),
        )
        .await;
    assert_eq!(code(&ada.get("/auth/v1/orgs/acme").await), "org_suspended");
    p.admin
        .ask(
            "PATCH",
            &format!("/auth/v1/manage/orgs/{id}"),
            json!({"suspended": false, "require_mfa": true}),
        )
        .await;
    assert_eq!(
        code(&ada.get("/auth/v1/orgs/acme").await),
        "org_mfa_required"
    );
    assert_eq!(
        eve.post("/auth/v1/invitations/accept", json!({"token": token}))
            .await
            .status,
        200,
        "a full organization used the invitation up"
    );
    assert_eq!(
        p.admin.get("/auth/v1/manage/orgs?q=acm").await.json()["total"],
        1
    );
    assert_eq!(
        p.admin
            .ask("DELETE", &format!("/auth/v1/manage/orgs/{id}"), Value::Null)
            .await
            .status,
        204
    );
}
