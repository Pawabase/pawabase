mod common;
use common::{quick, server};
use kernel::testing::PUBLISHABLE;
use pawabase_realtime::Limits;
use serde_json::json;
use std::time::Duration;

#[tokio::test(flavor = "multi_thread")]
async fn people_talk_see_each_other_and_read_what_was_said() {
    let s = server("rt_talk", quick()).await;
    s.rule(
        "chat:*",
        json!({"subscribe": true, "publish": "authenticated"}),
    )
    .await;
    let (mut ada, mut bob) = (s.open(Some("ada")).await, s.open(Some("bob")).await);
    ada.send(
        json!({"type": "subscribe", "channel": "chat:1", "ref": "a", "presence": {"name": "Ada"}}),
    )
    .await;
    assert_eq!(
        ada.next().await,
        json!({"type": "ack", "ref": "a", "ok": true, "channel": "chat:1"})
    );
    assert_eq!(
        ada.next().await,
        json!({"type": "presence_state", "channel": "chat:1", "members": []})
    );
    assert_eq!(ada.next().await["joins"][0]["user_id"], "ada");
    bob.send(
        json!({"type": "subscribe", "channel": "chat:1", "ref": "a", "presence": {"name": "Bob"}}),
    )
    .await;
    assert_eq!(
        bob.until("presence_state").await["members"][0]["meta"],
        json!({"name": "Ada"})
    );
    assert_eq!(
        ada.until("presence_diff").await["joins"][0]["meta"],
        json!({"name": "Bob"})
    );

    let ack = ada.ask(json!({"type": "publish", "channel": "chat:1", "event": "said", "payload": {"text": "hello"}})).await;
    let heard = bob.until("message").await;
    assert_eq!(
        (
            &heard["id"],
            &heard["event"],
            &heard["payload"],
            &heard["from"]
        ),
        (
            &ack["id"],
            &json!("said"),
            &json!({"text": "hello"}),
            &json!("ada")
        )
    );
    assert_eq!(
        s.http
            .post(
                "/realtime/v1/publish",
                json!({"channel": "chat:1", "event": "said", "payload": 2})
            )
            .await
            .json()["event"],
        "said"
    );
    assert_eq!(bob.until("message").await["from"], "server");

    let history = bob
        .ask(json!({"type": "history", "channel": "chat:1", "limit": 10}))
        .await;
    assert_eq!(
        history["messages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m["payload"].clone())
            .collect::<Vec<_>>(),
        [json!({"text": "hello"}), json!(2)]
    );
    let anyone = s.http.with(PUBLISHABLE, None);
    assert_eq!(
        anyone
            .get("/realtime/v1/channels/chat%3A1/history?limit=1")
            .await
            .json()["messages"][0]["payload"],
        2
    );
    assert_eq!(
        anyone
            .get("/realtime/v1/channels/chat%3A1/presence")
            .await
            .json()["members"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        anyone
            .post(
                "/realtime/v1/publish",
                json!({"channel": "chat:1", "payload": 1})
            )
            .await
            .status,
        403
    );

    drop(bob);
    assert_eq!(
        ada.until("presence_diff").await["leaves"][0]["user_id"],
        "bob"
    );
    let stats = s.http.get("/realtime/v1/manage/stats").await.json();
    assert_eq!(
        (
            &stats["connections"],
            &stats["channels"],
            &stats["messages"]
        ),
        (&json!(1), &json!(1), &json!(2))
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_channel_is_closed_to_whoever_its_rule_does_not_name() {
    let s = server("rt_rules", quick()).await;
    let (mut nobody, mut ada) = (s.open(None).await, s.open(Some("ada")).await);
    // without a rule a channel is open to whoever is signed in
    assert_eq!(nobody.join("private:x").await["error"], "forbidden");
    assert_eq!(ada.join("private:x").await["ok"], true);
    assert_eq!(nobody.join("open:x").await["error"], "forbidden");
    assert_eq!(ada.join("open:x").await["ok"], true);
    assert_eq!(s.server_socket().await.join("open:x").await["ok"], true);
    // the exact rule before the wide one; a person's own channel
    s.rule("*", json!({"subscribe": true, "publish": true}))
        .await;
    s.rule("locked:vault", json!({"subscribe": false})).await;
    s.rule("user:*", json!({"subscribe": {"eq": ["$record.segments.1", "$auth.user_id"]}, "publish": {"eq": ["$input.kind", "note"]}, "presence": false, "keep": 0})).await;
    assert_eq!(ada.join("locked:vault").await["error"], "forbidden");
    assert_eq!(ada.join("user:bob").await["error"], "forbidden");
    assert_eq!(ada.join("user:ada").await["ok"], true);
    assert_eq!(
        ada.ask(json!({"type": "publish", "channel": "user:ada", "payload": {"kind": "other"}}))
            .await["error"],
        "forbidden"
    );
    assert_eq!(
        ada.ask(json!({"type": "publish", "channel": "user:ada", "payload": {"kind": "note"}}))
            .await["ok"],
        true
    );
    assert_eq!(
        ada.ask(json!({"type": "history", "channel": "user:ada"}))
            .await["messages"],
        json!([])
    );
    assert_eq!(
        ada.ask(json!({"type": "presence", "channel": "user:ada", "meta": {}}))
            .await["error"],
        "forbidden"
    );
    assert_eq!(nobody.join("a b").await["ok"], false);
    // a rule that gets stricter takes people off
    assert_eq!(nobody.join("room:1").await["ok"], true);
    s.rule("room:*", json!({"subscribe": "authenticated"}))
        .await;
    assert_eq!(nobody.until("channel_closed").await["channel"], "room:1");
    // which policies are in use is written down, and forgotten with the rule
    s.sql(r#"INSERT INTO pb.policies (name, condition) VALUES ('staff', '{"role": "staff"}'), ('one', '"two"'), ('two', '"one"')"#).await;
    s.app.changed(kernel::app::Changed::Catalog).await.unwrap();
    let uses = async || {
        s.app
            .db()
            .await
            .unwrap()
            .query(
                "SELECT place || ' ' || policy FROM pb.policy_uses ORDER BY 1",
                &[],
            )
            .await
            .unwrap()
            .iter()
            .map(|r| r.get::<_, String>(0))
            .collect::<Vec<_>>()
    };
    s.rule(
        "room:*",
        json!({"subscribe": {"any": ["authenticated", "staff"]}, "publish": "staff"}),
    )
    .await;
    assert_eq!(
        uses().await,
        [
            "realtime:room:*.publish staff",
            "realtime:room:*.subscribe staff"
        ]
    );
    s.rule(
        "room:*",
        json!({"subscribe": "authenticated", "history": "staff"}),
    )
    .await;
    assert_eq!(uses().await, ["realtime:room:*.history staff"]);
    assert_eq!(
        s.http
            .ask(
                "PUT",
                "/realtime/v1/manage/channels/x",
                json!({"subscribe": "one"})
            )
            .await
            .status,
        400
    );
    // only servers manage rules, and a rule names policies that exist
    assert_eq!(
        s.http
            .with(PUBLISHABLE, None)
            .get("/realtime/v1/manage/channels")
            .await
            .status,
        403
    );
    assert_eq!(
        s.http
            .ask(
                "PUT",
                "/realtime/v1/manage/channels/x",
                json!({"subscribe": "no_such_policy"})
            )
            .await
            .status,
        400
    );
    assert_eq!(
        s.http
            .ask(
                "PUT",
                "/realtime/v1/manage/channels/resource:notes",
                json!({"subscribe": true})
            )
            .await
            .status,
        400
    );
    assert_eq!(
        s.http
            .get("/realtime/v1/manage/channels?per_page=1")
            .await
            .json()["total"],
        4
    );
    assert_eq!(
        s.http
            .ask("DELETE", "/realtime/v1/manage/channels/room:*", json!(null))
            .await
            .status,
        204
    );
    assert!(uses().await.is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_connection_lives_as_long_as_its_key_and_token() {
    let s = server("rt_tokens", quick()).await;
    assert_eq!(s.socket("pb_pk_wrong", None).await.code().await, 4001);
    assert_eq!(s.socket("", None).await.code().await, 4001);
    assert_eq!(
        s.socket(PUBLISHABLE, Some("not.a.token"))
            .await
            .code()
            .await,
        4003
    );
    assert_eq!(
        s.socket(PUBLISHABLE, Some(&s.token("ada", -60)))
            .await
            .code()
            .await,
        4003
    );
    // past its end by less than clocks may differ: let in, and closed as soon as that is over
    let mut late = s.socket(PUBLISHABLE, Some(&s.token("ada", -8))).await;
    assert_eq!(late.code().await, 4003);

    let mut ada = s.open(Some("ada")).await;
    let mut other = s.open(Some("bob")).await;
    assert_eq!(
        ada.ask(json!({"type": "auth", "token": s.token("ada", 900)}))
            .await["user_id"],
        "ada"
    );
    assert_eq!(
        ada.ask(json!({"type": "auth", "token": "broken"})).await["error"],
        "invalid_token"
    );
    assert_eq!(ada.join("private:x").await["ok"], true);
    s.app
        .end_sessions(&["session-ada".into()], 900)
        .await
        .unwrap();
    assert_eq!(ada.code().await, 4003);
    // signing out on an open socket takes away what only that person had
    assert_eq!(other.join("private:x").await["ok"], true);
    assert_eq!(
        other.ask(json!({"type": "auth", "token": null})).await["user_id"],
        json!(null)
    );
    assert_eq!(other.until("channel_closed").await["channel"], "private:x");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_slow_reader_is_dropped_and_holds_up_nobody() {
    let s = server(
        "rt_slow",
        Limits {
            queue_bytes: 200 << 10,
            ..quick()
        },
    )
    .await;
    s.rule("load:*", json!({"subscribe": true, "keep": 0}))
        .await;
    let (mut slow, mut quick) = (s.open(None).await, s.open(None).await);
    for socket in [&mut slow, &mut quick] {
        assert_eq!(socket.join("load:1").await["ok"], true);
    }
    let reader = tokio::spawn(async move {
        for _ in 0..1_000 {
            quick.until("message").await;
        }
    });
    let text = "x".repeat(20_000);
    // never reads: what the system buffers fills, then its queue
    for _ in 0..1_000 {
        assert_eq!(
            s.http
                .post(
                    "/realtime/v1/publish",
                    json!({"channel": "load:1", "payload": text})
                )
                .await
                .status,
            200
        );
    }
    tokio::time::timeout(Duration::from_secs(20), reader)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(
        s.http.get("/realtime/v1/manage/stats").await.json()["connections"],
        0,
        "the slow one is gone, the quick one was dropped by its reader"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn everything_has_a_limit() {
    let s = server(
        "rt_limits",
        Limits {
            connections: 3,
            per_person: 1,
            channels: 2,
            burst: 12.0,
            rate: 0.1,
            strikes: 3,
            message_bytes: 1_000,
            payload_bytes: 200,
            ..quick()
        },
    )
    .await;
    let mut ada = s.open(Some("ada")).await;
    assert_eq!(
        s.socket(PUBLISHABLE, Some(&s.token("ada", 60)))
            .await
            .code()
            .await,
        4429
    );
    for (channel, ok) in [
        ("private:1", true),
        ("private:2", true),
        ("private:3", false),
        ("private:1", true),
    ] {
        assert_eq!(ada.join(channel).await["ok"], ok);
    }
    assert_eq!(
        ada.ask(json!({"type": "publish", "channel": "private:1", "payload": "x".repeat(300)}))
            .await["error"],
        "payload_too_large"
    );
    ada.send(json!({"type": "publish", "payload": "x".repeat(1_200)}))
        .await;
    assert_eq!(ada.until("error").await["error"], "message_too_large");
    let _more = (s.open(None).await, s.open(None).await);
    assert_eq!(s.socket(PUBLISHABLE, None).await.code().await, 4429);
    for _ in 0..12 {
        ada.send(json!({"type": "ping"})).await;
    }
    assert_eq!(ada.code().await, 4008);
}

#[tokio::test(flavor = "multi_thread")]
async fn an_event_stream_hears_the_same() {
    let s = server("rt_sse", quick()).await;
    s.rule("news", json!({"subscribe": true})).await;
    let http = reqwest::Client::new();
    let get = |query: String| {
        http.get(format!("http://{}/realtime/v1/sse?{query}", s.at))
            .header("apikey", PUBLISHABLE)
            .send()
    };
    assert_eq!(
        get("channels=news,private:x".into())
            .await
            .unwrap()
            .status(),
        403
    );
    assert_eq!(
        get("channels=news&token=broken".into())
            .await
            .unwrap()
            .status(),
        401
    );
    let mut stream = get(format!(
        "channels=news,private:x&token={}",
        s.token("ada", 600)
    ))
    .await
    .unwrap();
    assert_eq!(stream.headers()["content-type"], "text/event-stream");
    let mut text = String::new();
    while !text.contains("\n\n") {
        text += std::str::from_utf8(&stream.chunk().await.unwrap().unwrap()).unwrap();
    }
    assert!(
        text.contains(r#""channels":["news","private:x"]"#),
        "{text}"
    );
    s.http
        .post(
            "/realtime/v1/publish",
            json!({"channel": "news", "event": "hi", "payload": {"n": 1}}),
        )
        .await;
    while !text.contains(r#""payload":{"n":1}"#) {
        text += std::str::from_utf8(&stream.chunk().await.unwrap().unwrap()).unwrap();
    }
    drop(stream);
    for _ in 0..50 {
        if s.http.get("/realtime/v1/manage/stats").await.json()["connections"] == 0 {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("a stream nobody reads is still open");
}
