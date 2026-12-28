//! What a project hosted by Pawabase Cloud reports of its use, and where its plan stops it.

use ax1s_auth::SigningKey;
use ax1s_http::Body;
use pawabase::{
    engine::{
        App,
        settings::Settings,
        testing::{self, Answer, Client, PUBLISHABLE, SECRET},
    },
    parts,
};
use serde_json::{Value, json};
use std::sync::Arc;

struct Project {
    app: Arc<App>,
    /// Cloud, in its own name.
    cloud: Client,
    owner: Client,
    visitor: Client,
}

fn signed(sub: &str) -> String {
    let until = chrono::Utc::now().timestamp() + 300;
    let said = json!({"role": "service_role", "sub": sub, "exp": until});
    SigningKey::from_ed25519(&[7; 32]).token("k1", &said).unwrap().into_string()
}

async fn project(name: &str) -> Project {
    drop(testing::app(name, parts::MIGRATIONS).await);
    let public = SigningKey::from_ed25519(&[7; 32]).public().to_jwk("k1").unwrap();
    let mut settings: Settings = testing::settings(name);
    settings.cloud_keys = vec![format!("k1:{}", public["x"].as_str().unwrap())];
    settings.functions.on = false;
    let app = App::open(settings, parts::MIGRATIONS).await.unwrap();
    let cloud = Client::new(&app, parts::parts(&app).await.unwrap(), &signed("cloud"));
    let (owner, visitor) = (cloud.with(SECRET, None), cloud.with(PUBLISHABLE, None));
    Project { app, cloud, owner, visitor }
}

impl Project {
    async fn plan(&self, limits: Value) {
        let plan = json!({"name": "Base", "limits": limits, "without": ["sso"]});
        let told = self.cloud.ask("PUT", "/platform/v1/plan", plan).await;
        assert_eq!(told.status, 200, "{}", told.json());
    }

    async fn used(&self, limit: &str) -> i64 {
        let usage = self.cloud.get("/ops/v1/manage/plan-usage").await.json();
        let row = usage["data"].as_array().unwrap().iter().find(|row| row["limit"] == limit);
        row.unwrap()["used"].as_i64().unwrap()
    }

    async fn upload(&self, name: &str, size: usize) -> Answer {
        let path = format!("/storage/v1/object/photos/{name}");
        let request = http::Request::post(path).header("content-type", "text/plain");
        self.owner.send(request.body(Body::from(vec![b'a'; size])).unwrap()).await
    }

    async fn sign_up(&self, name: &str) -> Answer {
        let who =
            json!({"email": format!("{name}@example.com"), "password": "correct horse battery"});
        self.visitor.post("/auth/v1/signup", who).await
    }
}

fn refused(answer: &Answer) {
    assert_eq!((answer.status.as_u16(), &answer.json()["error"]), (402, &json!("plan_limit")));
}

#[tokio::test]
async fn only_cloud_sets_the_plan() {
    let p = project("plan_who").await;
    let plan = json!({"name": "Enterprise", "limits": {}});
    let person = p.cloud.with(&signed("ada@example.com"), None);
    for someone in [&p.owner, &person, &p.visitor] {
        assert_eq!(someone.ask("PUT", "/platform/v1/plan", plan.clone()).await.status, 403);
    }
    p.plan(json!({"max_storage_bytes": 100})).await;
    let seen = person.get("/studio/api/platform/plan-usage").await.json();
    assert_eq!(seen["plan"], "Base", "the owner reads it in Studio");
}

#[tokio::test]
async fn files_are_counted_and_stop_at_the_plan() {
    let p = project("plan_files").await;
    p.plan(json!({"max_storage_bytes": 1000, "max_upload_bytes": 800, "max_buckets": 1})).await;
    let made = p.owner.post("/storage/v1/manage/buckets", json!({"name": "photos"})).await;
    assert_eq!(made.status, 201);
    refused(&p.owner.post("/storage/v1/manage/buckets", json!({"name": "more"})).await);

    assert_eq!(p.upload("a.txt", 700).await.status, 201);
    assert_eq!(p.used("max_storage_bytes").await, 700);
    refused(&p.upload("b.txt", 301).await);
    assert_eq!(p.upload("c.txt", 801).await.status, 413, "larger than one file may be");
    assert_eq!(p.upload("b.txt", 300).await.status, 201);
    assert_eq!(p.used("max_storage_bytes").await, 1000);

    // What is deleted makes room again.
    let gone = p.owner.ask("DELETE", "/storage/v1/object/photos/a.txt", Value::Null).await;
    assert!(gone.status.is_success());
    assert_eq!(p.used("max_storage_bytes").await, 300);
    assert_eq!(p.upload("d.txt", 600).await.status, 201);
}

#[tokio::test]
async fn people_count_once_a_month_and_known_ones_always_get_in() {
    let p = project("plan_people").await;
    p.plan(json!({"max_users_per_month": 2})).await;
    assert!(p.sign_up("ada").await.status.is_success());
    assert!(p.sign_up("eve").await.status.is_success());
    assert_eq!(p.used("max_users_per_month").await, 2);
    refused(&p.sign_up("bob").await);
    let who = json!({"email": "ada@example.com", "password": "correct horse battery"});
    let again = p.visitor.post("/auth/v1/token?grant_type=password", who).await;
    assert!(again.status.is_success(), "{}", again.json());
    assert_eq!(p.used("max_users_per_month").await, 2);
}

#[tokio::test]
async fn messages_stop_at_the_plan_and_are_kept_over_a_restart() {
    let p = project("plan_messages").await;
    p.plan(json!({"max_realtime_messages_per_month": 3})).await;
    let say = async || {
        let said = json!({"channel": "news", "event": "hi", "payload": {"n": 1}});
        p.owner.post("/realtime/v1/publish", said).await
    };
    for _ in 0..3 {
        let said = say().await;
        assert!(said.status.is_success(), "{}", said.json());
    }
    refused(&say().await);
    assert_eq!(p.used("max_realtime_messages_per_month").await, 3);

    // Of a month before there is nothing, and the month is not mixed up with this one.
    let old = p.cloud.get("/ops/v1/manage/plan-usage?month=2020-01").await.json();
    assert!(
        old["data"]
            .as_array()
            .unwrap()
            .iter()
            .all(|r| r["limit"] != "max_realtime_messages_per_month" || r["used"] == 0)
    );

    // Another start of the program knows the plan and what was used.
    let again = App::open(p.app.settings.clone(), parts::MIGRATIONS).await.unwrap();
    again.allowance.write_down(&again.db).await.unwrap();
    assert_eq!(again.allowance.plan().name, "Base");
    assert_eq!(again.allowance.used(pawabase::engine::allowance::Meter::Messages), 3);
}

#[tokio::test]
async fn a_held_project_answers_no_one_but_studio() {
    let p = project("plan_held").await;
    p.app.allowance.add(pawabase::engine::allowance::Meter::Traffic, 5_000);
    assert_eq!(p.used("monthly_bandwidth_bytes").await, 5_000);
    p.plan(json!({"monthly_bandwidth_bytes": 5_000})).await;
    refused(&p.visitor.get("/auth/v1/settings").await);
    assert_eq!(p.cloud.get("/studio/api/platform/plan-usage").await.status, 200);
    p.plan(json!({})).await;
    assert_ne!(p.visitor.get("/auth/v1/settings").await.status, 402);

    // Without a plan nothing stops.
    p.plan(json!({"rate_limit": 2})).await;
    for expected in [false, false, true] {
        assert_eq!(p.visitor.get("/auth/v1/settings").await.status == 429, expected);
    }
}
