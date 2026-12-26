//! The client against servers that are wrong, slow or lying.

mod common;

use ax1s_core::Kind as ErrorKind;
use ax1s_dns::{Dns, Kind, Server, Zone};
use common::{answer, name, run};
use std::{
    net::SocketAddr,
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    },
    time::Duration,
};
use tokio::net::UdpSocket;

/// A server over UDP that sends whatever messages `reply` makes, and counts the questions.
async fn fake(
    reply: impl Fn(&[u8]) -> Vec<Vec<u8>> + Send + 'static,
) -> (SocketAddr, Arc<AtomicUsize>) {
    let socket = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let addr = socket.local_addr().unwrap();
    let count = Arc::new(AtomicUsize::new(0));
    let counted = count.clone();
    tokio::spawn(async move {
        let mut buffer = [0; 4096];
        loop {
            let (length, from) = socket.recv_from(&mut buffer).await.unwrap();
            counted.fetch_add(1, Ordering::SeqCst);
            for message in reply(&buffer[..length]) {
                socket.send_to(&message, from).await.unwrap();
            }
        }
    });
    (addr, count)
}

const RESOLVER: u16 = 0x0180;
const GOOD: [u8; 4] = [10, 0, 0, 1];
const EVIL: [u8; 4] = [6, 6, 6, 6];

#[tokio::test]
async fn answers_that_do_not_belong_to_the_question_are_passed_over() {
    let (server, _) = fake(|query| {
        let good = answer(query, RESOLVER, &[GOOD]);
        let evil = answer(query, RESOLVER, &[EVIL]);
        let (mut id, mut other_name, mut other_kind) = (evil.clone(), evil.clone(), evil.clone());
        id[0] ^= 1;
        other_name[13] = b'x';
        let kind_at = query.len() - 11 - 3;
        other_kind[kind_at] = 28;
        let no_question = {
            let mut bytes = evil.clone();
            bytes.drain(12..query.len() - 11);
            bytes[5] = 0;
            bytes
        };
        vec![
            id,
            other_name,
            other_kind,
            no_question,
            vec![],
            vec![0; 5],
            query.to_vec(),
            good,
        ]
    })
    .await;
    assert_eq!(
        Dns::new([server]).ipv4("bank.test").await.unwrap(),
        [std::net::Ipv4Addr::from(GOOD)]
    );
}

#[tokio::test]
async fn answers_from_another_address_are_passed_over() {
    let socket = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let server = socket.local_addr().unwrap();
    tokio::spawn(async move {
        let mut buffer = [0; 4096];
        let (length, from) = socket.recv_from(&mut buffer).await.unwrap();
        let liar = UdpSocket::bind("127.0.0.1:0").await.unwrap();
        // The right id and question, from the wrong place.
        let evil = answer(&buffer[..length], RESOLVER, &[EVIL]);
        let _ = liar.send_to(&evil, from).await;
        tokio::time::sleep(Duration::from_millis(50)).await;
        socket
            .send_to(&answer(&buffer[..length], RESOLVER, &[GOOD]), from)
            .await
            .unwrap();
    });
    let found = Dns::new([server]).ipv4("bank.test").await.unwrap();
    assert_eq!(found, [std::net::Ipv4Addr::from(GOOD)]);
}

#[tokio::test]
async fn records_of_other_names_do_not_count() {
    let (server, _) = fake(|query| {
        let mut bytes = answer(query, RESOLVER, &[GOOD]);
        // One more record, for a name nobody asked for.
        bytes[7] = 2;
        bytes.extend(name("other.test"));
        bytes.extend([0, 1, 0, 1, 0, 0, 0, 60, 0, 4]);
        bytes.extend(EVIL);
        vec![bytes]
    })
    .await;
    let found = Dns::new([server]).ipv4("bank.test").await.unwrap();
    assert_eq!(found, [std::net::Ipv4Addr::from(GOOD)]);
}

#[tokio::test]
async fn the_next_server_is_asked_when_one_fails() {
    let (silent, silent_count) = fake(|_| vec![]).await;
    let (failing, failing_count) = fake(|query| vec![answer(query, 2, &[])]).await;
    let (good, _) = fake(|query| vec![answer(query, RESOLVER, &[GOOD])]).await;

    let dns = Dns::new([silent, failing, good]).timeout("50ms");
    assert_eq!(dns.ipv4("a.test").await.unwrap().len(), 1);
    assert_eq!(silent_count.load(Ordering::SeqCst), 1);
    assert_eq!(failing_count.load(Ordering::SeqCst), 1);

    let error = Dns::new([failing]).ipv4("a.test").await.unwrap_err();
    assert_eq!(error.kind(), ErrorKind::Unavailable);
    assert!(error.message().contains("SERVFAIL"), "{error}");

    let error = Dns::new([silent])
        .timeout("20ms")
        .retries(2)
        .ipv4("a.test")
        .await
        .unwrap_err();
    assert_eq!(error.kind(), ErrorKind::Timeout);
    assert_eq!(silent_count.load(Ordering::SeqCst), 1 + 3);

    let nobody = Dns::new([] as [SocketAddr; 0])
        .ipv4("a.test")
        .await
        .unwrap_err();
    assert_eq!(nobody.kind(), ErrorKind::Unavailable);
    let wrong = Dns::new([good]).txt("not a name").await.unwrap_err();
    assert_eq!(wrong.kind(), ErrorKind::Invalid);
}

#[tokio::test]
async fn servers_from_before_edns_are_asked_without_it() {
    let (server, count) = fake(|query| {
        if query[11] == 0 {
            return vec![answer(query, RESOLVER, &[GOOD])];
        }
        // Only a header, as some old servers send.
        vec![vec![query[0], query[1], 0x80, 1, 0, 0, 0, 0, 0, 0, 0, 0]]
    })
    .await;
    assert_eq!(Dns::new([server]).ipv4("a.test").await.unwrap().len(), 1);
    assert_eq!(count.load(Ordering::SeqCst), 2);
}

#[tokio::test]
async fn answers_are_kept_unless_told_not_to() {
    let (server, count) = fake(|query| vec![answer(query, RESOLVER, &[GOOD])]).await;
    let dns = Dns::new([server]);
    for name in ["a.test", "A.Test."] {
        dns.clone().ipv4(name).await.unwrap();
    }
    assert_eq!(count.load(Ordering::SeqCst), 1);
    // A proof that was just added must be seen.
    assert!(!dns.has_txt("a.test", "x").await.unwrap());
    assert!(!dns.has_txt("a.test", "x").await.unwrap());
    assert_eq!(count.load(Ordering::SeqCst), 3);

    let dns = dns.no_cache();
    dns.ipv4("a.test").await.unwrap();
    dns.ipv4("a.test").await.unwrap();
    assert_eq!(count.load(Ordering::SeqCst), 5);
}

#[tokio::test]
async fn an_alias_into_another_zone_is_followed() {
    let (server, _) = run(Server::new()
        .zone(
            Zone::new("one.test")
                .cname("www", "app.two.test")
                .cname("round", "round.two.test"),
        )
        .zone(
            Zone::new("two.test")
                .a("app", GOOD)
                .cname("round", "round.one.test"),
        ))
    .await;
    let dns = Dns::new([server]);
    let records = dns.lookup("www.one.test", Kind::A).await.unwrap();
    assert_eq!(records.len(), 1);
    assert_eq!(records[0].name, "app.two.test");
    let error = dns.ipv4("round.one.test").await.unwrap_err();
    assert_eq!(error.kind(), ErrorKind::Unavailable);
}

#[tokio::test]
async fn this_computer_and_addresses_need_no_server() {
    let dns = Dns::new([] as [SocketAddr; 0]);
    assert_eq!(dns.ip("app.localhost").await.unwrap().len(), 2);
    assert_eq!(dns.ip("::1").await.unwrap()[0].to_string(), "::1");
}
