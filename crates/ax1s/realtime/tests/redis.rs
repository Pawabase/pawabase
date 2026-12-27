//! Two servers that share one Redis. `AX1S_REDIS` names another than the one of the README.
#![cfg(feature = "redis")]

use ax1s_core::Id;
use ax1s_realtime::{Kind, Live, Subscription, Update};
use std::time::Duration;
use tokio::time::{sleep, timeout};

fn url() -> String {
    std::env::var("AX1S_REDIS").unwrap_or_else(|_| "redis://127.0.0.1:15502".into())
}

/// Asks every server of a cluster. Those that do not have a key say so, which is fine.
async fn admin(ask: redis::Pipeline) {
    let url = url().replace("redis-cluster://", "redis://");
    let mut done = false;
    for node in url.split(',') {
        let node = format!("redis://{}", node.trim_start_matches("redis://"));
        let client = redis::Client::open(node).unwrap();
        let mut one = client.get_multiplexed_async_connection().await.unwrap();
        done |= ask.query_async::<redis::Value>(&mut one).await.is_ok();
    }
    assert!(done);
}

async fn servers() -> (Live, Live, String) {
    let url = url();
    let (one, two) = tokio::join!(Live::redis(&url), Live::redis(&url));
    (one.unwrap(), two.unwrap(), format!("test:{}", Id::new()))
}

async fn next(topics: &mut Subscription) -> Update {
    timeout(Duration::from_secs(8), topics.next()).await.expect("nothing came")
}

async fn number(topics: &mut Subscription) -> u32 {
    match next(topics).await {
        Update::Message(message) => message.json().unwrap(),
        Update::Missed(_) => panic!("missed something"),
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn both_get_everything_in_the_same_order() {
    let (one, two, topic) = servers().await;
    one.publish(&topic, &0).await.unwrap();
    let mut a = one.subscribe([&*topic]).await.unwrap();
    let mut b = two.subscribe([&*topic]).await.unwrap();
    let (x, y) = (one.clone(), two.clone());
    let (t, u) = (topic.clone(), topic.clone());
    let write = |live: Live, topic: String, from: u32| async move {
        for n in 0..300 {
            live.publish(&topic, &(from + n)).name("n").from("me").await.unwrap();
        }
    };
    tokio::join!(tokio::spawn(write(x, t, 1000)), tokio::spawn(write(y, u, 2000))).0.unwrap();
    let mut all = Vec::new();
    for _ in 0..600 {
        let (Update::Message(p), Update::Message(q)) = (next(&mut a).await, next(&mut b).await)
        else {
            panic!("missed something")
        };
        assert_eq!((p.wire(), p.name(), p.from()), (q.wire(), Some("n"), Some("me")));
        all.push(p);
    }
    // Back on the other server, in the middle.
    let mut back = two.subscribe_after(&topic, all[590].place()).await.unwrap();
    for message in &all[591..] {
        assert_eq!(number(&mut back).await, message.json::<u32>().unwrap());
    }
    // And on one that starts only now.
    let new = Live::redis(&url()).await.unwrap();
    let mut back = new.subscribe_after(&topic, all[590].place()).await.unwrap();
    assert_eq!(number(&mut back).await, all[591].json::<u32>().unwrap());
    assert_eq!(new.recent(&topic).await.unwrap().last().unwrap().place(), all[599].place());
}

/// The connection is cut while messages are published. What was missed is fetched.
#[tokio::test(flavor = "multi_thread")]
async fn a_cut_connection_loses_nothing() {
    let (one, two, topic) = servers().await;
    let mut topics = two.subscribe([&*topic]).await.unwrap();
    for n in 0..150u32 {
        one.publish(&topic, &n).await.unwrap();
        if n == 50 {
            let mut kill = redis::pipe();
            kill.cmd("CLIENT").arg(&["KILL", "TYPE", "pubsub"]);
            admin(kill).await;
        }
    }
    for n in 0..150 {
        assert_eq!(number(&mut topics).await, n);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn members_are_known_everywhere() {
    let (one, two, topic) = servers().await;
    let mut news = two.subscribe([&*topic]).await.unwrap();
    news.watch_members(&topic).await.unwrap();
    let kind = |update| match update {
        Update::Message(message) => message.kind(),
        Update::Missed(_) => panic!("missed something"),
    };
    let here = one.enter(&topic, "ada", &"Ada").await.unwrap();
    let there = two.enter(&topic, "ada", &"Ada").await.unwrap();
    assert_eq!(kind(next(&mut news).await), Kind::Joined);
    let members = two.members(&topic).await.unwrap();
    assert_eq!((members.len(), members[0].info::<String>().unwrap()), (1, "Ada".into()));
    drop(here);
    sleep(Duration::from_secs(4)).await;
    assert_eq!(one.members(&topic).await.unwrap().len(), 1);
    drop(there);
    assert_eq!(kind(next(&mut news).await), Kind::Left);
    assert!(one.members(&topic).await.unwrap().is_empty());

    // A server that died: its name is not among those that say they are alive.
    let key = |part: &str| format!("ax1s:live:{{{topic}}}:{part}");
    let mut dead = redis::pipe();
    dead.hset(key("who"), "dead\nbob", "1").hset(key("times"), "bob", 1);
    admin(dead).await;
    assert!(one.members(&topic).await.unwrap().is_empty());
    assert_eq!(kind(next(&mut news).await), Kind::Left);
}

#[tokio::test]
async fn a_redis_that_is_not_there_is_an_error() {
    assert!(Live::redis("redis://127.0.0.1:1").await.is_err());
}
