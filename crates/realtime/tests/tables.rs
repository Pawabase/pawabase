mod common;
use common::{quick, server};
use kernel::{app::Changed, testing::PUBLISHABLE};
use serde_json::{Value, json};

#[tokio::test(flavor = "multi_thread")]
async fn a_change_is_told_to_whoever_may_read_the_row() {
    let s = server("rt_changes", quick()).await;
    s.notes().await;
    let (mut ada, mut bob, mut nobody, mut server) = (
        s.open(Some("ada")).await,
        s.open(Some("bob")).await,
        s.open(None).await,
        s.server_socket().await,
    );
    for socket in [&mut ada, &mut bob, &mut server] {
        assert_eq!(socket.join("resource:notes").await["ok"], true);
    }
    assert_eq!(nobody.join("resource:notes").await["error"], "forbidden");
    assert_eq!(ada.join("resource:pb.api_keys").await["ok"], false);
    s.sql("INSERT INTO notes VALUES (1, 'ada', 'mine', 'hush')")
        .await;
    let heard = ada.until("message").await;
    assert_eq!(
        (&heard["event"], &heard["from"]),
        (&json!("created"), &json!("server"))
    );
    assert_eq!(
        heard["payload"],
        json!({"resource": "notes", "change": "created", "record": {"id": 1, "owner_id": "ada", "body": "mine"}})
    );
    assert_eq!(
        server.until("message").await["payload"]["record"]["secret"],
        "hush"
    );
    bob.quiet().await;
    // given to someone else: the new owner hears, the old one is not shown the row
    s.sql("UPDATE notes SET owner_id = 'bob', body = 'yours'")
        .await;
    assert_eq!(
        bob.until("message").await["payload"]["record"]["body"],
        "yours"
    );
    ada.quiet().await;
    // and what ada once could read is not in her history any more
    assert_eq!(
        ada.ask(json!({"type": "history", "channel": "resource:notes"}))
            .await["messages"],
        json!([])
    );
    let history = bob
        .ask(json!({"type": "history", "channel": "resource:notes"}))
        .await;
    assert_eq!(
        history["messages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| (
                m["event"].as_str().unwrap(),
                m["payload"]["record"].get("secret")
            ))
            .collect::<Vec<_>>(),
        [("updated", None)]
    );
    // nobody but the table itself speaks on this channel
    for socket in [&mut ada, &mut server] {
        assert_eq!(
            socket
                .ask(json!({"type": "publish", "channel": "resource:notes", "payload": 1}))
                .await["error"],
            "forbidden"
        );
    }
    // the policy is taken away: so is the channel
    s.app
        .db()
        .await
        .unwrap()
        .execute(
            r#"UPDATE pb.tables SET settings = settings || '{"operations": {}}'"#,
            &[],
        )
        .await
        .unwrap();
    s.app.changed(Changed::Catalog).await.unwrap();
    assert_eq!(
        bob.until("channel_closed").await["channel"],
        "resource:notes"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn many_listeners_each_hear_their_own() {
    let s = server("rt_many", quick()).await;
    s.notes().await;
    let mut sockets = Vec::new();
    for n in 0..60 {
        let mut socket = s.open(Some(&format!("u{n}"))).await;
        assert_eq!(socket.join("resource:notes").await["ok"], true);
        sockets.push(socket);
    }
    s.sql("INSERT INTO notes SELECT n, 'u' || n, 'for ' || n FROM generate_series(0, 59) n")
        .await;
    for (n, socket) in sockets.iter_mut().enumerate() {
        assert_eq!(
            socket.until("message").await["payload"]["record"]["body"],
            format!("for {n}")
        );
    }
    for socket in sockets.iter_mut().step_by(20) {
        socket.quiet().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_live_query_follows_its_table() {
    let s = server("rt_live", quick()).await;
    s.notes().await;
    let ids = |frame: &Value| {
        frame["data"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| r["id"].as_i64().unwrap())
            .collect::<Vec<_>>()
    };
    let (mut ada, mut again) = (s.open(Some("ada")).await, s.open(Some("ada")).await);
    for socket in [&mut ada, &mut again] {
        socket.send(json!({"type": "query", "ref": "1", "id": "q", "resource": "notes", "query": {"filter": {"body": "ne.x"}, "limit": 5}})).await;
        assert_eq!(
            socket.next().await,
            json!({"type": "ack", "ref": "1", "ok": true, "id": "q"})
        );
        assert_eq!(
            socket.next().await,
            json!({"type": "query_result", "id": "q", "data": [], "total": 0})
        );
    }
    s.sql("INSERT INTO notes SELECT n, 'ada' FROM generate_series(1, 3) n")
        .await;
    // gathered into one answer
    for socket in [&mut ada, &mut again] {
        let result = socket.next().await;
        assert_eq!((ids(&result), &result["total"]), (vec![1, 2, 3], &json!(3)));
    }
    // nothing changed for ada
    s.sql("INSERT INTO notes VALUES (9, 'bob')").await;
    ada.quiet().await;
    // as someone else: their rows, at once
    assert_eq!(
        ada.ask(json!({"type": "auth", "token": s.token("bob", 600)}))
            .await["ok"],
        true
    );
    assert_eq!(ids(&ada.until("query_result").await), [9]);
    // who may not read any more is told so
    assert_eq!(
        ada.ask(json!({"type": "auth", "token": s.token("barred", 600)}))
            .await["ok"],
        true
    );
    assert_eq!(
        ada.until("query_closed").await,
        json!({"type": "query_closed", "id": "q", "reason": "Not you."})
    );
    assert_eq!(
        again.ask(json!({"type": "unquery", "id": "q"})).await["ok"],
        true
    );
    s.sql("INSERT INTO notes VALUES (10, 'ada')").await;
    again.quiet().await;
    assert_eq!(
        s.http.get("/realtime/v1/manage/stats").await.json()["live_queries"],
        0
    );

    assert_eq!(
        again
            .ask(json!({"type": "query", "id": "q", "resource": "nothing"}))
            .await["error"],
        "not_found"
    );
    assert_eq!(
        again
            .ask(json!({"type": "query", "id": "q", "resource": "notes", "query": {"where": 1}}))
            .await["error"],
        "bad_request"
    );
    let mut nobody = s.socket(PUBLISHABLE, None).await;
    assert_eq!(
        nobody
            .ask(json!({"type": "query", "id": "q", "resource": "notes"}))
            .await["error"],
        "forbidden"
    );
}
