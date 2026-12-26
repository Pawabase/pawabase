use crate::world::{Receiver, World};
use axum::{body::Body, http::Request};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use hmac::{Hmac, Mac};
use kernel::events::Events;
use serde_json::{Value, json};
use sha2::Sha256;

fn sign(key: &[u8], text: &str) -> Vec<u8> {
    Hmac::<Sha256>::new_from_slice(key)
        .unwrap()
        .chain_update(text)
        .finalize()
        .into_bytes()
        .to_vec()
}
/// Signed the way the Standard Webhooks libraries check it.
fn standard(secret: &str, id: &str, at: i64, body: &str) -> String {
    format!(
        "v1,{}",
        B64.encode(sign(
            &B64.decode(secret.trim_start_matches("whsec_")).unwrap(),
            &format!("{id}.{at}.{body}")
        ))
    )
}

#[tokio::test(flavor = "multi_thread")]
async fn messages_go_out_signed_and_are_tried_again() {
    let world = World::new("outgoing").await;
    let receiver = Receiver::new(|n| if n == 1 { 500 } else { 204 }).await;
    let made = world
        .admin
        .post(
            "/webhooks/v1/manage/outgoing",
            json!({"url": receiver.url, "events": ["orders.*"]}),
        )
        .await
        .json();
    let (id, secret) = (
        made["id"].as_str().unwrap(),
        made["secret"].as_str().unwrap(),
    );
    assert!(
        world
            .admin
            .get(&format!("/webhooks/v1/manage/outgoing/{id}"))
            .await
            .json()["secret"]
            .is_null()
    );
    for url in ["ftp://x.com", "not one", "http://user:pass@"] {
        assert_eq!(
            world
                .admin
                .post(
                    "/webhooks/v1/manage/outgoing",
                    json!({"url": url, "events": ["*"]})
                )
                .await
                .status,
            400,
            "{url}"
        );
    }
    for kind in ["orders.created", "users.created"] {
        Events::emit(
            &world.app.db().await.unwrap(),
            kind,
            &json!({"total": 5}),
            None,
            0,
        )
        .await
        .unwrap();
    }
    world.app.events.wake();
    let waiting = world
        .until("/webhooks/v1/manage/deliveries", 20, |d| {
            d["data"][0]["attempts"] == 1 && d["data"][0]["state"] == "waiting"
        })
        .await;
    assert_eq!(
        (
            waiting["total"].as_i64(),
            waiting["data"][0]["status"].as_i64()
        ),
        (Some(1), Some(500))
    );
    world.sql("UPDATE pb.jobs SET due_at = now()").await;
    world.app.jobs.wake();
    let delivery = waiting["data"][0]["id"].as_str().unwrap();
    let done = world
        .until(
            &format!("/webhooks/v1/manage/deliveries/{delivery}"),
            20,
            |d| d["state"] == "done",
        )
        .await;
    assert_eq!(
        done["tries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t["status"].as_i64().unwrap())
            .collect::<Vec<_>>(),
        [500, 204]
    );
    {
        let got = receiver.got.lock().unwrap();
        let said = |n: usize, name: &str| got[n].0[name].to_str().unwrap().to_owned();
        assert_eq!(
            said(0, "webhook-id"),
            said(1, "webhook-id"),
            "the same message has the same id"
        );
        for n in 0..2 {
            assert_eq!(
                said(n, "webhook-signature"),
                standard(
                    secret,
                    &said(n, "webhook-id"),
                    said(n, "webhook-timestamp").parse().unwrap(),
                    &got[n].1
                )
            );
        }
        assert_eq!(
            serde_json::from_str::<Value>(&got[0].1).unwrap()["type"],
            "orders.created"
        );
    }
    // for a day both secrets sign
    let new = world
        .admin
        .post(
            &format!("/webhooks/v1/manage/outgoing/{id}/rotate"),
            Value::Null,
        )
        .await
        .json()["secret"]
        .as_str()
        .unwrap()
        .to_owned();
    world
        .admin
        .post(
            &format!("/webhooks/v1/manage/deliveries/{delivery}/replay"),
            Value::Null,
        )
        .await;
    world
        .until("/webhooks/v1/manage/deliveries?state=done", 20, |d| {
            d["total"] == 2
        })
        .await;
    let got = receiver.got.lock().unwrap()[2].clone();
    let said = |name: &str| got.0[name].to_str().unwrap();
    for secret in [secret, &new] {
        assert!(said("webhook-signature").contains(&standard(
            secret,
            said("webhook-id"),
            said("webhook-timestamp").parse().unwrap(),
            &got.1
        )));
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_address_that_is_dead_is_turned_off() {
    let world = World::new("dead").await;
    let receiver = Receiver::new(|_| 503).await;
    let id = world
        .admin
        .post(
            "/webhooks/v1/manage/outgoing",
            json!({"url": receiver.url, "events": ["*"]}),
        )
        .await
        .json()["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let (at, test) = (
        format!("/webhooks/v1/manage/outgoing/{id}"),
        format!("/webhooks/v1/manage/outgoing/{id}/test"),
    );
    world.admin.post(&test, Value::Null).await;
    world
        .until("/webhooks/v1/manage/deliveries", 20, |d| {
            d["data"][0]["state"] == "failed"
        })
        .await;
    assert_eq!(world.admin.get(&at).await.json()["enabled"], true);
    world
        .sql("UPDATE fn.endpoints SET failing_since = now() - interval '4 days', failures = 20")
        .await;
    world.admin.post(&test, Value::Null).await;
    let off = world.until(&at, 20, |e| e["enabled"] == false).await;
    assert!(off["off_reason"].is_string());
    assert_eq!(world.admin.post(&test, Value::Null).await.status, 409);
    let on = world
        .admin
        .ask("PATCH", &at, json!({"enabled": true}))
        .await
        .json();
    assert_eq!(
        (
            on["enabled"].as_bool(),
            &on["off_reason"],
            &on["failing_since"]
        ),
        (Some(true), &Value::Null, &Value::Null)
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn messages_come_in_once_and_only_when_they_are_real() {
    let world = World::new("incoming").await;
    world.function("take", "export default async (req: Request, ctx: any) => ({ raw: await req.text(), event: ctx.event, by: ctx.trigger })", json!({})).await;
    let made = world
        .admin
        .post(
            "/webhooks/v1/manage/incoming",
            json!({"name": "stripe", "kind": "stripe", "secret": "whsec_abc", "function": "take"}),
        )
        .await;
    assert_eq!(
        (made.status.as_u16(), made.json()["has_secret"].as_bool()),
        (201, Some(true))
    );
    assert!(!String::from_utf8_lossy(&made.body).contains("whsec_abc"));
    assert_eq!(
        world
            .admin
            .post(
                "/webhooks/v1/manage/incoming",
                json!({"name": "x", "kind": "github"})
            )
            .await
            .status,
        400,
        "a kind that signs needs its secret"
    );

    let (now, body) = (
        chrono::Utc::now().timestamp(),
        r#"{"id":"evt_1",  "type":"invoice.paid"}"#,
    );
    let sender = world.anyone.with("", None);
    let send = async |at: i64, signature: String, body: &str| {
        sender
            .send(
                Request::post("/webhooks/v1/stripe")
                    .header("content-type", "application/json")
                    .header("cookie", "a=b")
                    .header("stripe-signature", format!("t={at},v1={signature}"))
                    .body(Body::from(body.to_owned()))
                    .unwrap(),
            )
            .await
            .status
            .as_u16()
    };
    let good = |at: i64, body: &str| hex::encode(sign(b"whsec_abc", &format!("{at}.{body}")));
    assert_eq!(send(now, good(now, body), body).await, 200);
    assert_eq!(
        send(now, good(now, body), body).await,
        200,
        "sent twice, the sender hears it was taken"
    );
    assert_eq!(
        send(now, good(now, body), &body.replace("evt_1", "evt_2")).await,
        401,
        "another body"
    );
    assert_eq!(
        send(
            now,
            hex::encode(sign(b"wrong", &format!("{now}.{body}"))),
            body
        )
        .await,
        401,
        "another secret"
    );
    assert_eq!(
        send(now - 600, good(now - 600, body), body).await,
        401,
        "an old one, caught and sent again"
    );
    assert_eq!(send(now, String::new(), body).await, 401);
    assert_eq!(
        sender.post("/webhooks/v1/nothing", json!({})).await.status,
        404
    );

    let list = world
        .until("/webhooks/v1/manage/received?state=done", 20, |r| {
            r["total"] == 1
        })
        .await;
    let (id, run) = (
        list["data"][0]["id"].as_str().unwrap(),
        list["data"][0]["run"].as_str().unwrap(),
    );
    assert_eq!(list["data"][0]["repeats"], 1);
    let run = world
        .admin
        .get(&format!("/functions/v1/manage/runs/{run}"))
        .await
        .json();
    assert_eq!(
        (
            run["result"]["body"]["raw"].as_str(),
            &run["result"]["body"]["event"]["type"],
            run["started_by"].as_str()
        ),
        (Some(body), &json!("invoice.paid"), Some("webhook:stripe")),
        "to the byte: {run}"
    );
    assert_eq!(world.number("SELECT count(*) FROM pb.jobs").await, 1);
    let one = world
        .admin
        .get(&format!("/webhooks/v1/manage/received/{id}"))
        .await
        .json();
    assert_eq!(
        (one["raw"].as_str(), &one["headers"]["cookie"]),
        (Some(body), &Value::Null)
    );
    assert_eq!(
        world
            .admin
            .post(
                &format!("/webhooks/v1/manage/received/{id}/replay"),
                Value::Null
            )
            .await
            .status,
        202
    );
    world
        .until(
            "/functions/v1/manage/runs?started_by=webhook&state=done",
            20,
            |r| r["total"] == 2,
        )
        .await;
}
