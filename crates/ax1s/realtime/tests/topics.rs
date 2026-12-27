//! Topics on their own, without sockets.

use ax1s_realtime::{Kind, Live, Place, Subscription, Update};
use std::time::Duration;
use tokio::time::{sleep, timeout};

async fn next(topics: &mut Subscription) -> Update {
    timeout(Duration::from_secs(5), topics.next()).await.expect("nothing came")
}

async fn number(topics: &mut Subscription) -> u32 {
    match next(topics).await {
        Update::Message(message) => message.json().unwrap(),
        Update::Missed(topic) => panic!("missed something of {topic}"),
    }
}

#[tokio::test]
async fn what_is_published_comes_in_order_and_only_to_its_topic() {
    let live = Live::memory().history(2000, "1m");
    live.publish("a", &0).await.unwrap(); // before anyone listens
    let mut both = live.subscribe(["a", "b"]).await.unwrap();
    let mut one = live.subscribe(["b"]).await.unwrap();
    assert_eq!((live.listeners("a"), live.listeners("b"), live.listeners("c")), (1, 2, 0));
    for n in 1..=1000 {
        live.publish("a", &n).await.unwrap();
    }
    for n in 1..=1000 {
        assert_eq!(number(&mut both).await, n);
    }
    live.publish("b", &7).name("said").from("ada").await.unwrap();
    let Update::Message(message) = next(&mut one).await else { panic!() };
    assert_eq!((message.topic(), message.name(), message.from()), ("b", Some("said"), Some("ada")));
    let wire: serde_json::Value = serde_json::from_slice(message.wire()).unwrap();
    let id = message.place().to_string();
    assert_eq!(
        wire,
        serde_json::json!({ "topic": "b", "data": 7, "name": "said", "from": "ada", "id": id })
    );
    drop(both);
    assert_eq!(live.listeners("a"), 0);
}

#[tokio::test]
async fn a_break_is_caught_up_on_as_far_as_it_is_kept() {
    let live = Live::memory().history(10, "1m");
    let first = live.publish("t", &1).await.unwrap();
    live.publish("t", &2).await.unwrap();
    let mut back = live.subscribe_after("t", first).await.unwrap();
    assert_eq!(number(&mut back).await, 2);
    assert_eq!(live.recent("t").await.unwrap().len(), 2);
    for n in 3..=20 {
        live.publish("t", &n).await.unwrap();
    }
    // Slower than what is kept: told once, and then from the oldest that is there.
    assert!(matches!(next(&mut back).await, Update::Missed(topic) if &*topic == "t"));
    assert_eq!(number(&mut back).await, 11);
    // Away for too long, or with an id of another life of the topic: from now on.
    for old in [first, "abc-5".parse::<Place>().unwrap()] {
        let mut late = live.subscribe_after("t", old).await.unwrap();
        assert!(matches!(next(&mut late).await, Update::Missed(_)));
        live.publish("t", &99).await.unwrap();
        assert_eq!(number(&mut late).await, 99);
    }
}

#[tokio::test]
async fn members_come_and_go() {
    let live = Live::memory();
    let mut news = live.subscribe(["room"]).await.unwrap();
    news.watch_members("room").await.unwrap();
    let kind = |update| match update {
        Update::Message(message) => {
            (message.kind(), message.json::<serde_json::Value>().unwrap()["id"].to_string())
        }
        Update::Missed(_) => panic!(),
    };
    let one = live.enter("room", "ada", &"Ada").await.unwrap();
    let two = live.enter("room", "ada", &"Ada L.").await.unwrap(); // another tab
    let bob = live.enter("room", "bob", &1).await.unwrap();
    assert_eq!(kind(next(&mut news).await), (Kind::Joined, "\"ada\"".into()));
    assert_eq!(kind(next(&mut news).await), (Kind::Joined, "\"bob\"".into()));
    let members = live.members("room").await.unwrap();
    assert_eq!(members.len(), 2);
    assert_eq!(members[0].info::<String>().unwrap(), "Ada L.");
    drop((one, bob));
    assert_eq!(kind(next(&mut news).await), (Kind::Left, "\"bob\"".into()));
    assert_eq!(live.members("room").await.unwrap().len(), 1);
    // Loading a page anew is not news.
    drop(two);
    sleep(Duration::from_millis(200)).await;
    let again = live.enter("room", "ada", &"Ada").await.unwrap();
    assert!(timeout(Duration::from_secs(4), news.next()).await.is_err());
    drop(again);
}

#[tokio::test]
async fn what_cannot_be_is_refused() {
    let live = Live::memory().max_message("10b");
    for name in ["", "a\nb", "a{b}", &"x".repeat(201)] {
        assert_eq!(live.publish(name, &1).await.unwrap_err().status(), 400);
        assert!(live.subscribe([name]).await.is_err());
    }
    assert_eq!(live.publish("a", &"x".repeat(20)).await.unwrap_err().status(), 413);
}

/// Many publish and many listen, come and go, all at once: everyone gets everything, in order.
#[tokio::test(flavor = "multi_thread", worker_threads = 8)]
async fn nothing_is_lost_in_a_crowd() {
    let live = Live::memory().history(100_000, "1m").history_size("100mb");
    let mut readers = Vec::new();
    for _ in 0..50 {
        let mut topics = live.subscribe(["x", "y"]).await.unwrap();
        readers.push(tokio::spawn(async move {
            let mut seen = [[0u32; 4]; 2];
            for _ in 0..2 * 4 * 500 {
                let Update::Message(message) = next(&mut topics).await else { panic!("missed") };
                let (from, n): (usize, u32) = message.json().unwrap();
                let last = &mut seen[usize::from(message.topic() == "y")][from];
                assert_eq!(n, *last + 1);
                *last = n;
            }
        }));
    }
    for topic in ["x", "y"] {
        for from in 0..4usize {
            let live = live.clone();
            tokio::spawn(async move {
                for n in 1..=500u32 {
                    live.publish(topic, &(from, n)).await.unwrap();
                    if n % 50 == 0 {
                        drop(live.subscribe([topic]).await.unwrap());
                        tokio::task::yield_now().await;
                    }
                }
            });
        }
    }
    for reader in readers {
        reader.await.unwrap();
    }
}
