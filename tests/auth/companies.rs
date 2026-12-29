//! Organizations' email domains, and their own sign-in.
use crate::common::*;
use ax1s_dns::{Server, Zone};
use ax1s_http::Body;
use http::Request;
use pawabase::engine::testing::{Answer, Client};
use serde_json::{Value, json};
use std::net::SocketAddr;

const HERE: &str = "https%3A%2F%2Fapp.example.com%2Fin";

/// Answers for `acme.test` with one record.
async fn dns(record: &str) -> SocketAddr {
    let zone = Zone::new("acme.test").txt("_pawabase-verification", record);
    let bound = Server::new().zone(zone).bind("127.0.0.1:0").await.unwrap();
    let at = bound.addr();
    tokio::spawn(bound.run());
    at
}

fn after<'a>(url: &'a str, name: &str) -> &'a str {
    url.split(['?', '&', '#']).find_map(|p| p.strip_prefix(&format!("{name}="))).unwrap_or("")
}

async fn visit(client: &Client, path: &str, cookie: &str) -> Answer {
    let request = Request::builder().uri(path).header("cookie", cookie);
    client.with("", None).send(request.body(Body::empty()).unwrap()).await
}

/// Goes to the company's sign-in and back. Gives back where the browser ends up.
async fn through(p: &Project, idp: &Idp, name: &str, claims: Value) -> String {
    let gone = visit(&p.client, &format!("/auth/v1/authorize/{name}?redirect_to={HERE}"), "").await;
    assert_eq!(gone.status, 303, "{}", String::from_utf8_lossy(&gone.body));
    let to = gone.headers["location"].to_str().unwrap().to_owned();
    let cookie = gone.headers["set-cookie"].to_str().unwrap().split(';').next().unwrap().to_owned();
    idp.say("1", "x@acme.test", true, after(&to, "nonce"));
    for (key, value) in claims.as_object().unwrap() {
        idp.says.lock().unwrap()[key] = value.clone();
    }
    let path = format!("/auth/v1/callback/{name}?code=c&state={}", after(&to, "state"));
    let back = visit(&p.client, &path, &cookie).await;
    assert_eq!(back.status, 303, "{}", String::from_utf8_lossy(&back.body));
    back.headers["location"].to_str().unwrap().to_owned()
}

/// An organization with a proved domain and its own sign-in.
async fn company(p: &Project, idp: &Idp) -> i64 {
    let (_, owner) = p.person("owner@example.com").await;
    let made = owner.post("/auth/v1/orgs", json!({"slug": "acme", "name": "Acme"})).await;
    assert_eq!(made.status, 201, "{}", made.json());
    let id = p.count("SELECT id FROM auth.orgs").await;
    let domains = format!("/auth/v1/manage/orgs/{id}/domains");
    let domain = json!({"domain": "@Acme.test", "verified": true, "join": "off"});
    let given = p.admin.post(&domains, domain).await;
    assert_eq!((given.status.as_u16(), &given.json()["domain"]), (201, &json!("acme.test")));
    let made = p
        .admin
        .post(
            "/auth/v1/manage/sso-connections",
            json!({
                "name": "acme-okta", "type": "oidc", "organization": "acme", "enabled": true,
                "settings": {"issuer": idp.address, "client_id": "our-id", "client_secret": "our-secret"},
                "groups_attribute": "realm.groups",
                "role_mapping": {"Leads": "admin", "Everyone": "member"},
            }),
        )
        .await;
    assert_eq!(made.status, 201, "{}", made.json());
    assert_eq!(made.json()["state"], "active");
    assert!(!made.json().to_string().contains("our-secret"));
    id
}

#[tokio::test(flavor = "multi_thread")]
async fn a_domain_is_proved_in_dns() {
    // the word in the record is only known later, so the server is started twice on one database
    let p =
        quiet_with("auth_domains", |s| s.dns_servers = vec!["127.0.0.1:9".parse().unwrap()]).await;
    let (_, owner) = p.person("owner@acme.test").await;
    let (_, other) = p.person("other@example.com").await;
    for (who, slug) in [(&owner, "acme"), (&other, "other")] {
        let made = who.post("/auth/v1/orgs", json!({"slug": slug, "name": slug})).await;
        assert_eq!(made.status, 201, "{}", made.json());
    }
    let own = "/auth/v1/orgs/acme/domains";
    for wrong in ["gmail.com", "localhost", "127.0.0.1", "a b.com", "-x.com", ""] {
        assert_eq!(owner.post(own, json!({"domain": wrong})).await.status, 422, "{wrong}");
    }
    let sent = json!({"domain": "acme.test", "join": "suggest", "verified": true});
    let added = owner.post(own, sent.clone()).await;
    // a member cannot say it is proved
    assert_eq!((added.status.as_u16(), &added.json()["verified"]), (201, &json!(false)));
    assert_eq!(code(&owner.post(own, sent.clone()).await), "domain_exists");
    assert_eq!(other.get(own).await.status, 404);
    let owners = json!({"domain": "b.test", "role": "owner"});
    assert_eq!(owner.post(own, owners).await.status, 422);
    let missing = owner.post(&format!("{own}/acme.test/verify"), json!({})).await;
    assert_eq!(code(&missing), "dns_record_missing");

    let record = added.json()["dns_record"].clone();
    assert_eq!(record["name"], "_pawabase-verification.acme.test");
    let at = dns(record["value"].as_str().unwrap()).await;
    let p2 = again(&p, at).await;
    let owner = p2.token(&p2.sign_in("owner@acme.test", PASSWORD).await.json());
    let proved = owner.post(&format!("{own}/acme.test/verify"), json!({})).await;
    assert_eq!((proved.status.as_u16(), &proved.json()["verified"]), (200, &json!(true)));
    assert!(proved.json()["dns_record"].is_null());

    // another may say so too, and not prove it: the record holds another word
    let other = p2.token(&p2.sign_in("other@example.com", PASSWORD).await.json());
    assert_eq!(other.post("/auth/v1/orgs/other/domains", sent).await.status, 201);
    let theirs = "/auth/v1/orgs/other/domains/acme.test/verify";
    assert_eq!(code(&other.post(theirs, json!({})).await), "dns_record_missing");
    let id = p2.count("SELECT id FROM auth.orgs WHERE slug = 'other'").await;
    let forced = p2
        .admin
        .ask(
            "PATCH",
            &format!("/auth/v1/manage/orgs/{id}/domains/acme.test"),
            json!({"verified": true}),
        )
        .await;
    assert_eq!(code(&forced), "domain_taken");

    // people with an address there see it and can join
    let (_, ada) = p2.person("ada@acme.test").await;
    p2.run("UPDATE auth.users SET email_verified_at = NULL WHERE email = 'ada@acme.test'").await;
    assert_eq!(ada.get("/auth/v1/joinable-orgs").await.json()["data"], json!([]));
    assert_eq!(ada.post("/auth/v1/joinable-orgs/acme/join", json!({})).await.status, 404);
    p2.run("UPDATE auth.users SET email_verified_at = now()").await;
    assert_eq!(ada.get("/auth/v1/joinable-orgs").await.json()["data"][0]["slug"], "acme");
    assert_eq!(ada.post("/auth/v1/joinable-orgs/other/join", json!({})).await.status, 404);
    let joined = ada.post("/auth/v1/joinable-orgs/acme/join", json!({})).await;
    assert_eq!(joined.json()["role"], "member", "{}", joined.json());
    assert_eq!(ada.get("/auth/v1/joinable-orgs").await.json()["data"], json!([]));
    assert_eq!(ada.get(own).await.status, 403);

    // or are in as soon as they sign in
    let path = format!("{own}/acme.test");
    assert_eq!(owner.ask("PATCH", &path, json!({"join": "join"})).await.status, 200);
    p2.person("bob@acme.test").await;
    p2.run("UPDATE auth.users SET email_verified_at = now()").await;
    assert_eq!(p2.sign_in("bob@acme.test", PASSWORD).await.status, 200);
    let bobs = "SELECT count(*) FROM auth.org_members m JOIN auth.users u ON u.id = m.user_id \
        WHERE u.email = 'bob@acme.test'";
    assert_eq!(p2.count(bobs).await, 1);
    // with every seat taken, someone still signs in
    p2.run("UPDATE auth.orgs SET max_members = 3 WHERE slug = 'acme'").await;
    p2.person("eve@acme.test").await;
    p2.run("UPDATE auth.users SET email_verified_at = now()").await;
    assert_eq!(p2.sign_in("eve@acme.test", PASSWORD).await.status, 200);
    assert_eq!(p2.count(&bobs.replace("bob@", "eve@")).await, 0);
    assert_eq!(owner.ask("DELETE", &path, json!(null)).await.status, 204);
}

#[tokio::test(flavor = "multi_thread")]
async fn people_come_in_through_their_company() {
    let (p, idp) = (quiet("auth_sso").await, Idp::start().await);
    // whoever took the address before without proving it does not keep the account
    let (_, squatter) = p.person("ada@acme.test").await;
    p.run("UPDATE auth.users SET email_verified_at = NULL WHERE email = 'ada@acme.test'").await;
    let id = company(&p, &idp).await;
    p.set(json!({"signup_enabled": false})).await;

    let found = p.client.post("/auth/v1/sso/lookup", json!({"email": "New@acme.test"})).await;
    assert_eq!(found.json()["connection"], "acme-okta", "{}", found.json());
    assert_eq!(found.json()["organization"]["slug"], "acme");
    let none = p.client.post("/auth/v1/sso/lookup", json!({"email": "new@example.com"})).await;
    assert_eq!(none.status, 404);

    let ada =
        json!({"sub": "7", "email": "ada@acme.test", "realm": {"groups": ["everyone", "leads"]}});
    let to = through(&p, &idp, "acme-okta", ada).await;
    let session = json!({"access_token": after(&to, "access_token")});
    assert_ne!(session["access_token"], "", "{to}");
    let me = p.token(&session);
    let orgs = me.get("/auth/v1/orgs").await.json();
    assert_eq!(
        (&orgs["data"][0]["slug"], &orgs["data"][0]["role"]),
        (&json!("acme"), &json!("admin"))
    );
    assert_eq!(p.count("SELECT count(*) FROM auth.users WHERE email = 'ada@acme.test'").await, 1);
    assert_eq!(p.sign_in("ada@acme.test", PASSWORD).await.status, 400);
    assert_ne!(squatter.get("/auth/v1/user/sessions").await.status, 200);

    // her groups there decide each time; nobody new needs open sign-up; no group: the usual role
    let ada = json!({"sub": "7", "email": "ada@acme.test", "realm": {"groups": "Everyone"}});
    through(&p, &idp, "acme-okta", ada).await;
    let admins = "SELECT count(*) FROM auth.org_members WHERE role = 'admin'";
    assert_eq!(p.count(admins).await, 0);
    through(&p, &idp, "acme-okta", json!({"sub": "8", "email": "bob@acme.test"})).await;
    assert_eq!(p.count("SELECT count(*) FROM auth.org_members WHERE role = 'member'").await, 2);

    // it is believed about its own domain only
    for (sub, email) in [("9", "owner@example.com"), ("8", "owner@example.com"), ("9", "")] {
        let to = through(&p, &idp, "acme-okta", json!({"sub": sub, "email": email})).await;
        assert_eq!(after(&to, "access_token"), "", "{to}");
    }
    p.run("UPDATE auth.users SET email = 'bob@example.com' WHERE email = 'bob@acme.test'").await;
    let to = through(&p, &idp, "acme-okta", json!({"sub": "8", "email": "bob@acme.test"})).await;
    assert_eq!(after(&to, "access_token"), "", "{to}");

    // without trust, the provider has to say the address is confirmed
    let path = "/auth/v1/manage/sso-connections/acme-okta";
    assert_eq!(p.admin.ask("PATCH", path, json!({"trust_email": false})).await.status, 200);
    let unsure = json!({"sub": "10", "email": "cy@acme.test", "email_verified": false});
    let to = through(&p, &idp, "acme-okta", unsure).await;
    assert_eq!(after(&to, "access_token"), "", "{to}");

    // where members need a second step, they come in without the organization until they have one
    p.run("UPDATE auth.orgs SET require_mfa = true").await;
    let ada = json!({"sub": "7", "email": "ada@acme.test"});
    let to = through(&p, &idp, "acme-okta", ada).await;
    assert_ne!(after(&to, "access_token"), "", "{to}");

    // suspended, nobody comes in
    p.run("UPDATE auth.orgs SET suspended_at = now()").await;
    let to = through(&p, &idp, "acme-okta", json!({"sub": "7", "email": "ada@acme.test"})).await;
    assert_eq!(after(&to, "access_token"), "", "{to}");
    assert_eq!(
        p.admin.ask("DELETE", &format!("/auth/v1/manage/orgs/{id}"), json!(null)).await.status,
        204
    );
    assert_eq!(p.count("SELECT count(*) FROM auth.sso").await, 0);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_only_way_in() {
    let (p, idp) = (quiet("auth_sso_required").await, Idp::start().await);
    p.person("ada@acme.test").await;
    company(&p, &idp).await;
    let path = "/auth/v1/manage/sso-connections/acme-okta";
    let change = async |body: Value| p.admin.ask("PATCH", path, body).await;
    assert_eq!(p.sign_in("ada@acme.test", PASSWORD).await.status, 200);
    let now = change(json!({"required": true, "settings": {"client_secret": "••••••••"}})).await;
    assert_eq!((now.status.as_u16(), &now.json()["required"]), (200, &json!(true)));

    let refused = p.sign_in("ada@acme.test", PASSWORD).await;
    assert_eq!((refused.status.as_u16(), code(&refused).as_str()), (403, "sso_required"));
    assert_eq!(refused.json()["details"]["connection"], "acme-okta");
    let new = json!({"email": "new@acme.test", "password": PASSWORD});
    assert_eq!(code(&p.client.post("/auth/v1/signup", new).await), "sso_required");
    assert_eq!(p.sign_in("owner@example.com", PASSWORD).await.status, 200);
    let to = through(&p, &idp, "acme-okta", json!({"sub": "7", "email": "ada@acme.test"})).await;
    assert_ne!(after(&to, "access_token"), "", "the secret is still there: {to}");

    // what cannot be
    for (wrong, status) in [
        (json!({"type": "saml"}), 422),
        (json!({"default_role": "owner"}), 422),
        (json!({"role_mapping": {"x": "nobody"}}), 422),
        (json!({"settings": {"idp_cert": "x"}}), 422),
        (json!({"settings": {"client_secret": ""}}), 422),
        (json!({"enabled": false, "required": true}), 422),
    ] {
        assert_eq!(change(wrong.clone()).await.status, status, "{wrong}");
    }
    let all = "/auth/v1/manage/sso-connections";
    let second = json!({"name": "again", "organization": "acme"});
    assert_eq!(p.admin.post(all, second).await.status, 409);
    let provider = json!({"client_id": "x", "client_secret": "y", "issuer": idp.address});
    let taken = p.admin.ask("PUT", "/auth/v1/manage/providers/acme-okta", provider).await;
    assert_eq!(taken.status, 409, "{}", taken.json());
    let person = p.token(&p.sign_in("owner@example.com", PASSWORD).await.json());
    assert_eq!(person.get(all).await.status, 403);
    let tested = p.admin.post(&format!("{path}/test"), json!({})).await;
    assert_eq!(tested.json()["ok"], true, "{}", tested.json());

    // off, passwords work again, and nobody goes there
    let off = change(json!({"enabled": false})).await;
    assert_eq!(
        (&off.json()["required"], &off.json()["state"]),
        (&json!(false), &json!("disabled"))
    );
    assert_eq!(p.sign_in("ada@acme.test", PASSWORD).await.status, 200);
    let gone =
        visit(&p.client, &format!("/auth/v1/authorize/acme-okta?redirect_to={HERE}"), "").await;
    assert_eq!(gone.status, 404);

    // another issuer: who was known there is not known here
    assert_eq!(p.count("SELECT count(*) FROM auth.identities").await, 1);
    change(json!({"settings": {"issuer": "https://login.example.com"}})).await;
    assert_eq!(p.count("SELECT count(*) FROM auth.identities").await, 0);
    assert_eq!(p.admin.ask("DELETE", path, json!(null)).await.status, 204);
}
